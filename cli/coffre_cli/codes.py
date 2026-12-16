"""Codes de sortie de la CLI (docs/API.md § 4) et l'exception qui les porte.

Un code est une PROMESSE faite à l'appelant : 3 dit « rien n'est parti », 5 dit « on ne sait
pas, relis ». Les confondre fait croire qu'une écriture a échoué alors qu'elle a eu lieu (R17).
"""

SUCCES = 0
ABSENT = 1  # absent (lecture) ; existe déjà sans --force (add)
USAGE = 2  # usage : valeur en argument, forme refusée, nom hors du jeu canonique
CONNEXION = 3  # connexion impossible — RIEN n'a été envoyé
INCONNUE = 5  # issue INCONNUE — la requête est partie, la réponse manque : relire
CONFLIT = 6  # conflit persistant après une relecture (409 répété)
REFUSE = 7  # appareil refusé (403, ou portier : commande refusée)
INTEGRITE = 8  # contrôle d'intégrité échoué (sceau, chaîne, id, épingle) — rien sur stdout
SESSION_PERIMEE = 9  # session périmée : l'épingle du matériau ne désigne plus cles/perso.age (docs/SESSION.md)
VERIFICATEUR_ABSENT = 10  # ssh-keygen absent, inutilisable ou hors délai : REFUS, jamais « passe » (FORMAT § 11.1)
# L'appareil est connu et ACTIF, mais sa fiche n'a pas la capacité de l'opération (403 `capacite_refusee`,
# API § 7.2). Distinct du 7 : « fais approuver cette capacité » n'est pas « ton appareil est inconnu ou révoqué ».
CAPACITE_REFUSEE = 11


class ErreurCoffre(Exception):
    """Toute sortie en échec de la CLI passe par ici : un code ET un message pour stderr.

    Le message ne porte JAMAIS une valeur du coffre : des noms, des identifiants, des empreintes.
    """

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
