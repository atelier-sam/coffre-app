"""L'application FastAPI (API.md § 2). Un passe-plat : les décisions vivent dans metier.py.

Routes : `GET /sante` (sans appareil), `GET /v1/etat`, `GET /v1/journal?depuis=`,
`PUT|DELETE /v1/entrees/{magasin}/{id}`, `POST /v1/lots`.

Deux gardes en tête de chaîne (ASGI pur, AVANT le routage) :
  · IDENTITÉ : toute route sauf `/sante` exige UN en-tête `X-Coffre-Appareil` d'un appareil
    ACTIF de `config/appareils.json` — sinon 403, sans lire le corps ; une route inconnue sans
    appareil rend donc 403, pas 404 (on ne dit rien de la surface à qui n'est pas admis). Elle
    pose aussi les CAPACITÉS de l'appareil (`state.caps`, API § 7.2) : `ecrire:<magasin>` est
    contrôlé par opération dans metier.py, `journal` sur GET /v1/journal ;
  · CORPS BORNÉ : 16 Mio (API § 1-2). Au-delà : `POST /v1/lots` ⇒ 400 `lot_invalide`
    (`detail: "trop_grand"`), toute autre route ⇒ 413. Un `Content-Length` annoncé au-delà est
    refusé sans rien lire ; sinon le compteur coupe dès la borne franchie.
Toute réponse est un objet JSON compact d'UNE ligne (le portier la recopie telle quelle dans
`{"statut":…,"corps":…}`) — 404, 405 et 500 compris : aucune page HTML, aucune réponse texte.
La documentation interactive (/docs, /openapi.json) est COUPÉE : la surface est ce contrat-ci.
"""
from __future__ import annotations

import json
import sys
import traceback
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from .appareils import ConfigurationAppareils, droits
from .config import Chemins
from .depot import RX_APPAREIL
from .metier import Service
from .regles import TAILLE_LOT_MAX

ROUTE_SANTE = "/sante"


def _json_brut(statut: int, corps: dict):
    donnees = json.dumps(corps, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return {
        "type": "http.response.start", "status": statut,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(donnees)).encode())],
    }, {"type": "http.response.body", "body": donnees}


async def _repondre(send, statut: int, corps: dict) -> None:
    debut, corps_msg = _json_brut(statut, corps)
    await send(debut)
    await send(corps_msg)


def _action_de(methode: str, chemin: str) -> str:
    if chemin == "/v1/lots":
        return "lot"
    if methode == "PUT":
        return "ecrire"
    if methode == "DELETE":
        return "supprimer"
    return "lecture"


class Identite:
    def __init__(self, app, service: Service):
        self.app = app
        self.service = service

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == ROUTE_SANTE:
            await self.app(scope, receive, send)
            return
        valeurs = [v for (k, v) in scope.get("headers", []) if k.lower() == b"x-coffre-appareil"]
        nom: Optional[str] = valeurs[0].decode("latin-1") if len(valeurs) == 1 else None
        action = _action_de(scope.get("method", ""), scope["path"])
        forme = nom if (nom and RX_APPAREIL.fullmatch(nom)) else None
        try:
            caps = await run_in_threadpool(droits, nom, self.service.chemins.appareils)
        except ConfigurationAppareils as e:
            print("coffre-service: %s — toute requête refusée (500)" % e, file=sys.stderr, flush=True)
            await run_in_threadpool(self.service.refuser, forme, action, "configuration_appareils")
            await _repondre(send, 500, {"erreur": "configuration_appareils"})
            return
        if caps is None:
            await run_in_threadpool(self.service.refuser, forme, action, "appareil_refuse")
            await _repondre(send, 403, {"erreur": "appareil_refuse"})
            return
        # `caps` : lu UNE fois par requête, ici ; les routes le passent au métier (API § 7.2).
        etat = scope.setdefault("state", {})
        etat["appareil"] = nom
        etat["caps"] = caps
        await self.app(scope, receive, send)


class BorneCorps:
    def __init__(self, app, service: Service, limite: int = TAILLE_LOT_MAX):
        self.app = app
        self.service = service
        self.limite = limite

    async def _refuser(self, scope, send) -> None:
        appareil = scope.get("state", {}).get("appareil")
        if scope["path"] == "/v1/lots":
            statut, corps = 400, {"erreur": "lot_invalide", "detail": "trop_grand"}
        else:
            statut, corps = 413, {"erreur": "trop_grand"}
        await run_in_threadpool(self.service.refuser, appareil, _action_de(scope.get("method", ""), scope["path"]),
                                corps["erreur"])
        await _repondre(send, statut, corps)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for k, v in scope.get("headers", []):
            if k.lower() == b"content-length":
                try:
                    annonce = int(v)
                except ValueError:
                    await _repondre(send, 400, {"erreur": "requete_invalide"})
                    return
                if annonce > self.limite:
                    await self._refuser(scope, send)
                    return
        tampon = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            tampon += message.get("body", b"")
            if len(tampon) > self.limite:
                await self._refuser(scope, send)
                return
            if not message.get("more_body", False):
                break
        rejoue = False

        async def rejouer():
            nonlocal rejoue
            if not rejoue:
                rejoue = True
                return {"type": "http.request", "body": bytes(tampon), "more_body": False}
            return await receive()

        await self.app(scope, rejouer, send)


def creer_app(chemins: Chemins, service: Optional[Service] = None) -> FastAPI:
    svc = service or Service(chemins)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def repondre(r) -> JSONResponse:
        statut, corps = r
        return JSONResponse(corps, status_code=statut)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request, exc):
        erreur = {404: "route_inconnue", 405: "methode_non_admise"}.get(exc.status_code, "requete_invalide")
        return JSONResponse({"erreur": erreur}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation(_request, _exc):
        return JSONResponse({"erreur": "requete_invalide"}, status_code=400)

    @app.exception_handler(Exception)
    async def _interne(_request, exc):
        print("coffre-service: exception non traitée : %s" % "".join(
            traceback.format_exception_only(type(exc), exc)).strip()[:300], file=sys.stderr, flush=True)
        return JSONResponse({"erreur": "interne"}, status_code=500)

    @app.get(ROUTE_SANTE)
    def sante():
        # {"ok": true} et RIEN d'autre (pas de tête, pas de compte : M4 / R1).
        return JSONResponse({"ok": True}) if svc.sain() else JSONResponse({"ok": False}, status_code=500)

    @app.get("/v1/etat")
    def etat():
        return repondre(svc.etat())

    @app.get("/v1/journal")
    def journal(request: Request):
        # La capacité `journal` d'abord (403 avant tout 400) : un appareil qui ne l'a pas n'apprend rien.
        refus = svc.exiger(request.state.appareil, "lecture", "journal", request.state.caps)
        if refus is not None:
            return repondre(refus)
        valeurs = request.query_params.getlist("depuis")
        if len(valeurs) != 1 or set(request.query_params.keys()) != {"depuis"}:
            return JSONResponse({"erreur": "requete_invalide"}, status_code=400)
        return repondre(svc.lire_journal(valeurs[0]))

    @app.put("/v1/entrees/{magasin}/{entree_id}")
    async def put(magasin: str, entree_id: str, request: Request):
        corps = await request.body()
        return repondre(await run_in_threadpool(svc.put, request.state.appareil, magasin, entree_id, corps,
                                                request.state.caps))

    @app.delete("/v1/entrees/{magasin}/{entree_id}")
    async def delete(magasin: str, entree_id: str, request: Request):
        corps = await request.body()
        return repondre(await run_in_threadpool(svc.delete, request.state.appareil, magasin, entree_id, corps,
                                                request.state.caps))

    @app.post("/v1/lots")
    async def lots(request: Request):
        corps = await request.body()
        return repondre(await run_in_threadpool(svc.lot, request.state.appareil, corps, request.state.caps))

    # L'ordre d'empilement : la DERNIÈRE ajoutée est la plus extérieure. Identité d'abord (un
    # inconnu n'obtient même pas la lecture de son corps), puis la borne du corps.
    app.add_middleware(BorneCorps, service=svc)
    app.add_middleware(Identite, service=svc)
    return app
