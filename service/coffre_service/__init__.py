"""coffre_service : le service SEUL ÉCRIVAIN du coffre (API.md § 2, FORMAT.md).

Il ordonne, versionne, authentifie, journalise et refuse les doublons sur des identifiants
opaques. Il NE DÉCHIFFRE RIEN et ne détient AUCUNE clé (FORMAT § 0.2) : il valide des en-têtes
age (nombre et types de stanzas), jamais un contenu.

Modules :
  config      chemins lus dans l'environnement, SANS défaut (un défaut désignerait la prod)
  git         git en sous-processus, environnement minimal, aucun hook
  verrou      flock exclusif sur depot.git/coffre.lock, attente bornée
  bech32      décodage Bech32 (BIP 173, sans la borne des 90 caractères, comme age)
  age         en-tête age v1 et fichiers .age-recipients
  depot       état d'un commit, transaction par la plomberie + update-ref <neuf> <ancien>
  regles      validations des écritures (API § 2) et construction du plan d'écriture
  journal     journal JSON Lines mensuel, sans nom
  appareils   config/appareils.json
  api         l'application FastAPI (routes, réponses EXACTES d'API.md)
  admin       initialiser, ecrire-cles, bundle, gc
  __main__    la commande `coffre-service`
"""

FORMAT = 1
PREFIXE_COMMIT = "coffre/v1"
MAGASINS = ("perso", "infra", "serveur")
