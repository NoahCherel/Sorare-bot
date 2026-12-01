# Observateur de marché Sorare + alertes : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un programme Python qui tourne sur le PC de Noah et fait deux choses. Il enregistre toutes les mises en vente et ventes de cartes foot Limited et Rare. Quand une carte est mise en vente nettement sous sa valeur estimée, il l'affiche sur une page locale (`http://localhost:8765`) qui envoie aussi une notification Windows. Il n'achète rien.

**Architecture:** Une connexion websocket (ActionCable) à Sorare porte deux abonnements GraphQL : les nouvelles mises en vente (`anyCardWasUpdated`) et les offres acceptées (`tokenOfferWasUpdated`). Chaque événement est enregistré dans une base SQLite locale. Les nouvelles annonces passent ensuite par un worker qui estime la valeur de la carte : c'est la médiane des ventes récentes du même joueur, de la même rareté, de la même saison et de la même éligibilité (in-season ou classic), obtenue avec la requête HTTP `tokenPrices`. Si le prix demandé est assez bas, le worker enregistre l'alerte. Un petit serveur web local, lancé par le bot, sert une page qui affiche les alertes en direct et le rapport : volumes par jour et résultat des alertes simulées. La commande `report` affiche le même rapport dans le terminal.

**Tech Stack:** Python 3.12, `websockets` (seule dépendance d'exécution), `sqlite3`, `urllib`, `http.server` et `statistics` de la bibliothèque standard, une page HTML avec du JavaScript simple (sans framework ni build), `pytest`.

**Spec:** pas de document de design séparé. Les décisions prises avec Noah sont listées dans *Contexte* et *Global Constraints* ci-dessous.

## Contexte

- Phase 1 de ce projet : observer et alerter, sans rien acheter. L'achat et la revente automatiques (phase 2) ne viendront que si les chiffres de la phase 1 montrent que la stratégie rapporte.
- Marché choisi : **football, raretés `limited` et `rare`**.
- Questions auxquelles le `report` doit répondre après une semaine : combien de ventes par jour et par rareté, combien de temps une annonce reste en ligne avant d'être vendue, et si les alertes auraient permis de gagner de l'argent.
- Faits vérifiés dans le schéma (`https://api.sorare.com/graphql/schema`, le 2026-12-01) et le README de `github.com/sorare/api` :
  - Websocket `wss://ws.sorare.com/cable`, sous-protocole `actioncable-v1-json`, canal `GraphqlChannel`. Seul `currentUserWasUpdated` exige d'être connecté.
  - `anyCardWasUpdated(events: [CardWasUpdatedEvent!], rarities: [Rarity!], sports: [Sport!])` renvoie `{ card, eventType }`. L'événement `offer_event_opened` signale une nouvelle mise en vente.
  - `tokenOfferWasUpdated(sports: [Sport!])` se déclenche quand une offre est acceptée, annulée ou expirée, pas quand elle est créée.
  - `MonetaryAmount` contient `eurCents: Int`. `TokenOffer.type` vaut `SINGLE_SALE_OFFER`, `DIRECT_OFFER` ou `SINGLE_BUY_OFFER`. `TokenOffer.status` est une `String` dont les valeurs ne sont pas documentées.
  - `tokens.tokenPrices(playerSlug: String!, rarity: Rarity!, season: Int, seasonEligibility: SeasonEligibility, from: ISO8601DateTime, …)` renvoie `[TokenPrice!]!`, chaque élément ayant `{ amounts, card, date }`.
  - Limites : 20 appels par minute sans clé, 200 avec une clé API. La clé se crée soi-même sur `sorare.com/settings/developer` et passe dans l'en-tête HTTP `APIKEY`. En cas de dépassement, l'API répond 429 avec `Retry-After`. Profondeur maximale d'une requête anonyme : 7.
  - Le README prévient que le serveur peut arrêter d'envoyer des données sans couper la connexion.
- Faits observés en direct pendant la Task 1 (détails et fichiers dans `tests/fixtures/README.md`) :
  - Une offre acceptée a `status == "accepted"`. Le flux `OnOffer` envoie aussi `opened`, `cancelled`, `pending_migration`, `ready_for_scoring` et `settlable`.
  - Dans une `SINGLE_SALE_OFFER`, la carte est dans `senderSide.anyCards` et le prix dans `receiverSide.amounts`.
  - `liveSingleSaleOffer.id` (OnListing) et `id` (OnOffer) sont identiques (`SingleSaleOffer:<uuid>`) : c'est la clé d'offre.
  - **`eurCents` est nul quand le vendeur fixe son prix en ETH, USD ou GBP** (3 annonces sur 30 dans la capture). Il faut donc convertir ces prix en euros, sinon le bot les ignorerait.
  - `config { exchangeRate { ethRates { eurCents usdCents gbpCents } } }` donne la valeur d'1 ETH en centimes de chaque devise (par exemple `eurCents: 156372` le 2026-12-01). Cette requête est anonyme.
  - `config { marketFeeRateBasisPoints }` vaut `500` : les frais de marché Sorare sont bien de 5 %.
  - La première trame de chaque abonnement peut porter une donnée nulle, et certaines annonces arrivent avec `liveSingleSaleOffer: null`.

## Global Constraints

- Python ≥ 3.12. Une seule dépendance d'exécution : `websockets>=14` (le paramètre `additional_headers` de `websockets.connect` date de la version 14). En dev : `pytest`. Pas de `python-dotenv`, pas de `gql`, pas de `httpx`.
- Lecture seule : aucune mutation GraphQL, aucun mot de passe Sorare, aucun JWT, aucune clé de wallet. Le seul secret est `SORARE_API_KEY` (facultatif mais recommandé). Il vit dans `.env`, qui est gitignoré, et n'apparaît jamais dans un log ni sur la page.
- Le programme ne contacte que `api.sorare.com` et `ws.sorare.com`. Pas de Telegram ni d'autre service de notification.
- La page locale est servie sur `127.0.0.1:8765` uniquement, jamais sur `0.0.0.0` : elle n'est pas visible depuis le réseau local.
- Filtre de marché : `sports: [FOOTBALL]`, `rarities: [limited, rare]`.
- Tous les prix sont stockés en entiers, en centimes d'euro. Un prix fixé en ETH, USD ou GBP est converti en euros avec les taux de `config.exchangeRate.ethRates`, rafraîchis toutes les heures. Les horodatages sont en ISO 8601 UTC et mesurés à la réception.
- Une erreur réseau n'arrête jamais le bot : on la logue et on continue.
- Valeurs par défaut : `DISCOUNT=0.20`, `MIN_SALES=3`, `LOOKBACK_DAYS=30`, 20 ventes au plus dans la médiane, cache des prix 6 h, reconnexion après 300 s sans donnée, attente entre deux reconnexions de 5 s doublée jusqu'à 60 s, `FEE_RATE=0.05`. Écart minimal entre deux appels HTTP à l'API : 3 s sans clé, 0,3 s avec clé. Cet écart ne s'applique qu'aux vrais appels, pas aux prix servis par le cache.
- Texte vu par Noah (page, notifications, rapport) : en français.

## Review Focus

1. **Websocket muette** : la connexion reste ouverte et les pings continuent, mais plus aucune donnée n'arrive. Le bot doit se reconnecter et se réabonner seul. Test : Task 1, `test_stream_reconnects_when_no_data`.
2. **Rafale d'annonces** : le bot n'espace que ses vrais appels à l'API, et sur un 429 il attend la durée de `Retry-After` puis réessaie. Il ne prend pas de retard sur les prix déjà en cache et ne perd pas d'annonce en silence. Tests : Task 3, `test_graphql_paces_calls` et `test_graphql_retries_after_429`.
3. **Doublons** : une même offre reçue deux fois (après une reconnexion par exemple) donne une seule ligne et une seule alerte. Tests : Task 4 `test_save_listing_dedupes`, Task 5 `test_evaluate_alerts_once`.
4. **Prix hors euro et offres atypiques** : un prix fixé en ETH, USD ou GBP (`eurCents` nul) est converti en euros, jamais ignoré. Les lots de plusieurs cartes, les échanges directs, les Super Rare et les montants sans aucune devise sont ignorés, et ne faussent jamais les volumes ou les prix. Tests : Task 2, `test_to_eur_cents_converts_other_currencies` et `test_parse_sale_ignores_non_simple_sales`.
5. **Carte avec peu de ventes récentes** : sous `MIN_SALES` ventes de la même saison, pas de valeur estimée, donc pas d'alerte. Une carte rare et chère ne doit pas passer pour une bonne affaire. Test : Task 5, `test_evaluate_no_alert_when_few_sales`.

## Structure des fichiers

```
pyproject.toml            dépendances, config pytest
.gitignore                .env, *.db, .venv/, __pycache__/
.env.example              variables documentées (sans valeurs)
sorare_bot/
  __init__.py
  __main__.py             CLI : capture | run | report
  queries.py              toutes les chaînes GraphQL (un seul endroit à corriger si l'API change)
  cable.py                client ActionCable : trames, flux avec reconnexion et watchdog
  parse.py                payloads → Listing / Sale (pur, testé sur des payloads réels)
  pricing.py              fair_value, is_deal, margin (pur)
  api.py                  appel GraphQL HTTP (espacement, 429/Retry-After) + recent_prices
  store.py                SQLite : tables, insertions dédupliquées, rapports, dernières alertes
  web.py                  serveur local 127.0.0.1:8765 : la page + deux routes JSON
  page.html               la page (HTML, CSS et JavaScript dans un seul fichier)
  bot.py                  settings, evaluate, boucle run
tests/
  fixtures/               payloads réels capturés en Task 1 + README.md des faits observés
  test_cable.py  test_parse.py  test_pricing.py  test_api.py  test_store.py  test_web.py  test_bot.py
```

---

### Task 1 : Projet, client websocket et capture de payloads réels

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `sorare_bot/__init__.py`, `sorare_bot/queries.py`, `sorare_bot/cable.py`, `sorare_bot/__main__.py`
- Create: `tests/test_cable.py`, `tests/fixtures/*.json`, `tests/fixtures/README.md`

**Interfaces:**
- Produces (`queries.py`) : constantes `ON_LISTING`, `ON_OFFER`, `RECENT_PRICES` (texte exact ci-dessous) et `SUBSCRIPTIONS: dict[str, str] = {"OnListing": ON_LISTING, "OnOffer": ON_OFFER}`.
- Produces (`cable.py`) :
  - `WS_URL = "wss://ws.sorare.com/cable"`
  - `identifier(name: str) -> str` renvoie `json.dumps({"channel": "GraphqlChannel", "channelId": name})`
  - `subscribe_frame(name: str) -> str`
  - `execute_frame(name: str, query: str) -> str`
  - `parse_frame(frame: str) -> tuple[str, str | None, Any]` renvoie `(kind, name, payload)` avec `kind` parmi `"welcome" | "ping" | "confirm" | "reject" | "data" | "error" | "other"`
  - `async def stream(subscriptions: dict[str, str], *, api_key: str | None = None, url: str = WS_URL, idle_timeout: float = 300, min_backoff: float = 5) -> AsyncIterator[tuple[str, dict]]` produit `(name, result_data)` sans fin

- [ ] **Step 1 : Scaffold.** `pyproject.toml` : `requires-python = ">=3.12"`, `dependencies = ["websockets>=14"]`, extra `dev = ["pytest"]`, `[tool.pytest.ini_options] testpaths = ["tests"]`. `.env.example` contient `SORARE_API_KEY=`, `DISCOUNT=0.20` et `DB_PATH=sorare.db`, chacun avec une ligne de commentaire en français. Pour `SORARE_API_KEY` : « recommandé : sans clé, le bot est limité à 20 appels par minute ; à créer sur sorare.com/settings/developer ». Ensuite : `python -m venv .venv` et `.venv\Scripts\pip install -e .[dev]`.

- [ ] **Step 2 : Écrire `queries.py`** avec ce texte exact (profondeur ≤ 7) :

```graphql
subscription OnListing {
  anyCardWasUpdated(events: [offer_event_opened], rarities: [limited, rare], sports: [FOOTBALL]) {
    eventType
    card {
      slug rarityTyped seasonYear inSeasonEligible
      anyPlayer { slug displayName }
      liveSingleSaleOffer { id receiverSide { amounts { eurCents } } senderSide { anyCards { slug } } }
    }
  }
}

subscription OnOffer {
  tokenOfferWasUpdated(sports: [FOOTBALL]) {
    id status type
    senderSide { amounts { eurCents } anyCards { slug rarityTyped seasonYear inSeasonEligible anyPlayer { slug } } }
    receiverSide { amounts { eurCents } anyCards { slug } }
  }
}

query RecentPrices($playerSlug: String!, $rarity: Rarity!, $season: Int, $eligibility: SeasonEligibility, $from: ISO8601DateTime) {
  tokens { tokenPrices(playerSlug: $playerSlug, rarity: $rarity, season: $season, seasonEligibility: $eligibility, from: $from) { date amounts { eurCents } } }
}
```

On demande les deux côtés de l'offre (montants et cartes) parce que l'ordre vendeur/acheteur d'une `SINGLE_SALE_OFFER` doit être confirmé en Step 8. (Fait en Task 1. La Task 2 ajoute ensuite toutes les devises dans `amounts`, ainsi que la requête `EXCHANGE_RATE`.)

- [ ] **Step 3 : Écrire les tests qui doivent échouer** dans `tests/test_cable.py` :

```python
def test_parse_frame_kinds():
    ident = identifier("OnListing")
    data = {"anyCardWasUpdated": {"eventType": "offer_event_opened"}}
    assert parse_frame('{"type":"welcome"}') == ("welcome", None, None)
    assert parse_frame('{"type":"ping","message":1}')[0] == "ping"
    assert parse_frame(json.dumps({"type": "confirm_subscription", "identifier": ident})) == ("confirm", "OnListing", None)
    assert parse_frame(json.dumps({"type": "reject_subscription", "identifier": ident}))[:2] == ("reject", "OnListing")
    assert parse_frame(json.dumps({"identifier": ident, "message": {"result": {"data": data}, "more": True}})) == ("data", "OnListing", data)
    assert parse_frame(json.dumps({"identifier": ident, "message": {"result": {"data": None}, "more": True}}))[0] == "other"
    errs = [{"message": "depth"}]
    assert parse_frame(json.dumps({"identifier": ident, "message": {"result": {"errors": errs}}})) == ("error", "OnListing", errs)

def test_execute_frame_shape():
    f = json.loads(execute_frame("OnListing", "subscription OnListing { x }"))
    assert f["command"] == "message"
    assert json.loads(f["identifier"]) == {"channel": "GraphqlChannel", "channelId": "OnListing"}
    assert json.loads(f["data"]) == {"query": "subscription OnListing { x }", "variables": {}, "operationName": "OnListing", "action": "execute"}
```

`test_stream_yields_data_after_confirm` : un serveur local `websockets.serve(handler, "localhost", 0)` envoie `welcome`. Il répond à chaque `subscribe` par `confirm_subscription`, puis à l'`execute` par une trame de données. On vérifie que `stream({"OnListing": "q"}, url=f"ws://localhost:{port}")` produit `("OnListing", data)` en moins de 2 s.

`test_stream_reconnects_when_no_data` : le serveur envoie `welcome` puis un `ping` toutes les 0,05 s, et jamais de données. On consomme `stream(..., idle_timeout=0.3, min_backoff=0.01)` sous `asyncio.wait_for(..., 1.5)`, ce qui doit lever `TimeoutError`. Ensuite, le compteur de connexions du serveur doit être ≥ 2.

Les tests async passent par `asyncio.run(...)` dans des tests synchrones, sans `pytest-asyncio`.

- [ ] **Step 4 : Lancer les tests.** `.venv\Scripts\pytest tests/test_cable.py -v` doit ÉCHOUER (ImportError).

- [ ] **Step 5 : Implémenter `cable.py`.** À la connexion, envoyer : sous-protocole `actioncable-v1-json`, en-tête `APIKEY` si `api_key` (via `additional_headers`), et un `subscribe_frame` par abonnement. Envoyer l'`execute_frame` d'un abonnement quand son `confirm` arrive. Logger `reject` et `error` avec le nom de l'abonnement. Le watchdog compte le temps depuis la dernière trame `data`, pas depuis le dernier ping, car le serveur peut continuer à pinger sans plus rien envoyer. Après `idle_timeout`, ou sur n'importe quelle exception réseau : logger, fermer, attendre (backoff doublé de `min_backoff` jusqu'à 60 s, remis à zéro après une trame `data`), se reconnecter.

- [ ] **Step 6 : Relancer les tests.** `.venv\Scripts\pytest tests/test_cable.py -v` doit PASSER.

- [ ] **Step 7 : Ajouter la commande `capture`.** `python -m sorare_bot capture N` écrit les N premières trames `data` de chaque abonnement dans `tests/fixtures/{name}_{i}.json` (le `result.data` brut, indenté), puis s'arrête.

- [ ] **Step 8 : Capture en direct.** Lancer `.venv\Scripts\python -m sorare_bot capture 30` (peut prendre plusieurs minutes). Résultat attendu : au moins 30 fichiers `OnListing_*.json`, et parmi les `OnOffer_*.json`, au moins une offre acceptée de type `SINGLE_SALE_OFFER`. S'il n'y en a pas, relancer avec un N plus grand. Si un abonnement est rejeté ou renvoie une erreur, corriger `queries.py` (au besoin avec `https://api.sorare.com/graphql/playground`), puis recommencer. Si c'est la connexion elle-même qui est refusée (erreur HTTP pendant la poignée de main websocket), s'arrêter et prévenir Noah avec le code d'erreur.

  Noter dans `tests/fixtures/README.md` les faits observés :
  - (a) la valeur exacte de `status` pour une offre acceptée ;
  - (b) pour une `SINGLE_SALE_OFFER`, quel côté porte la carte et quel côté porte le prix ;
  - (c) si `eurCents` est rempli quand le vendeur a fixé son prix en ETH ;
  - (d) si `liveSingleSaleOffer.id` (OnListing) et `id` (OnOffer) désignent la même offre. Si ce n'est pas le cas : trouver dans le playground le champ de `TokenOffer` qui a la même valeur des deux côtés (par exemple `blockchainId`), l'ajouter aux deux abonnements dans `queries.py`, recapturer, puis noter quel champ sert de clé d'offre. Task 2 met ce champ dans `offer_id` ;
  - (e) si `https://sorare.com/football/cards/{slug}` ouvre bien la carte.

  Les tâches 2 à 5 s'appuient sur ces faits.

- [ ] **Step 9 : Commit.** `git add pyproject.toml .gitignore .env.example sorare_bot tests` puis `git commit -m "feat: ActionCable client and real payload capture"`.

---

### Task 2 : Parser les payloads en annonces et ventes (avec conversion en euros)

**Files:**
- Create: `sorare_bot/parse.py`, `tests/test_parse.py`
- Modify: `sorare_bot/queries.py`, `tests/fixtures/*.json` (nouvelle capture), `tests/fixtures/README.md`

**Interfaces:**
- Consumes : la commande `capture` et les faits de `tests/fixtures/README.md` (Task 1).
- Produces (`queries.py`) : dans `ON_LISTING` et `ON_OFFER`, les deux `receiverSide { amounts { … } }` demandent maintenant `amounts { eurCents usdCents gbpCents wei lamport referenceCurrency }`. Même chose pour `amounts` dans `RECENT_PRICES`. Le reste des requêtes ne change pas. Nouvelle constante :

```graphql
query ExchangeRate { config { exchangeRate { ethRates { eurCents usdCents gbpCents lamport } } } }
```

  exposée sous le nom `EXCHANGE_RATE`.
- Produces (`parse.py`) :

```python
EthRates = dict[str, int]   # valeur d'1 ETH : {"eurCents": 156372, "usdCents": 170772, "gbpCents": 130648, "lamport": <int>}

@dataclass(frozen=True)
class Listing:
    offer_id: str; card_slug: str; player_slug: str; player_name: str
    rarity: str; season_year: int; in_season: bool; price_eur_cents: int

@dataclass(frozen=True)
class Sale:
    offer_id: str; card_slug: str; player_slug: str
    rarity: str; season_year: int; in_season: bool; price_eur_cents: int

RARITIES = {"limited", "rare"}
ACCEPTED_STATUS = "accepted"
def to_eur_cents(amounts: dict | None, eth_rates: EthRates | None) -> int | None
def parse_listing(data: dict, eth_rates: EthRates | None) -> Listing | None   # data = result.data de OnListing
def parse_sale(data: dict, eth_rates: EthRates | None) -> Sale | None         # data = result.data de OnOffer
```

`to_eur_cents` : si `eurCents` est renseigné, elle le renvoie. Sinon, elle prend le montant de la devise indiquée par `referenceCurrency` et le convertit avec `eth_rates`, en arrondissant à l'entier :
- `WEI` : `int(wei) * eth_rates["eurCents"] / 10**18` ;
- `USD` : `usdCents * eth_rates["eurCents"] / eth_rates["usdCents"]` ;
- `GBP` : `gbpCents * eth_rates["eurCents"] / eth_rates["gbpCents"]` ;
- `LAMPORT` : `int(lamport) * eth_rates["eurCents"] / eth_rates["lamport"]`.

Elle renvoie `None` si `amounts` ou `eth_rates` est `None` (pour un prix hors euro), si le montant de la devise est nul, ou si la devise est inconnue. `wei` et `lamport` arrivent sous forme de chaînes.

`offer_id` contient l'identifiant `SingleSaleOffer:<uuid>`, le même pour la mise en vente et pour la vente (fait (d)).

- [ ] **Step 1 : Mettre à jour `queries.py`** comme décrit ci-dessus.

- [ ] **Step 2 : Recapturer.** Lancer `.venv\Scripts\python -m sorare_bot capture 30`, qui remplace les anciennes fixtures. Il faut au moins une offre acceptée de type `SINGLE_SALE_OFFER` et au moins une annonce dont `referenceCurrency` n'est pas `EUR`. Sinon, relancer avec un N plus grand. Mettre à jour les noms de fichiers cités dans `tests/fixtures/README.md` pour les faits (a) à (e), et ajouter un fait **(f)** : pour chaque `referenceCurrency` observée, quels champs de `amounts` sont remplis. Si, pour une annonce hors euro, le champ de sa devise est lui aussi nul, s'arrêter et prévenir le coordinateur avec `ask`.

- [ ] **Step 3 : Écrire les tests qui doivent échouer.** Les tests retrouvent les fixtures par leur contenu (par exemple « la première `OnOffer_*.json` avec `status == "accepted"` et `type == "SINGLE_SALE_OFFER"` »), jamais par leur numéro. Taux utilisés dans les tests : `RATES = {"eurCents": 150000, "usdCents": 160000, "gbpCents": 130000, "lamport": 10_000_000_000}`.

```python
def test_to_eur_cents_converts_other_currencies():
    assert to_eur_cents({"eurCents": 700, "referenceCurrency": "EUR"}, RATES) == 700
    assert to_eur_cents({"eurCents": None, "wei": "10000000000000000", "referenceCurrency": "WEI"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "usdCents": 1600, "referenceCurrency": "USD"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "gbpCents": 1300, "referenceCurrency": "GBP"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "lamport": "100000000", "referenceCurrency": "LAMPORT"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "wei": None, "referenceCurrency": "WEI"}, RATES) is None
    assert to_eur_cents({"eurCents": None, "wei": "1", "referenceCurrency": "WEI"}, None) is None
    assert to_eur_cents(None, RATES) is None
```

  - `test_parse_listing_from_fixture` : pour chaque `OnListing_*.json`, `parse_listing(data, RATES)` renvoie soit `None`, soit un `Listing` avec `rarity in RARITIES`, `price_eur_cents > 0` et un `offer_id` qui commence par `SingleSaleOffer:`. Au moins un fichier doit donner un `Listing`. L'annonce hors euro trouvée au Step 2 doit donner un `Listing` avec `price_eur_cents > 0`.
  - `test_parse_listing_ignores_card_without_live_offer` : on copie une fixture et on met `liveSingleSaleOffer` à `None`, ce qui doit donner `None`.
  - `test_parse_ignores_null_first_frame` : `parse_listing({"anyCardWasUpdated": None}, RATES)` et `parse_sale({"tokenOfferWasUpdated": None}, RATES)` renvoient `None`.
  - `test_parse_sale_from_accepted_fixture` : la fixture d'offre acceptée donne un `Sale` avec `price_eur_cents > 0`, et son `card_slug` est celui de `senderSide.anyCards[0].slug`.
  - `test_parse_sale_ignores_non_simple_sales` : partir de cette même fixture et la modifier. Chacun des cas suivants doit donner `None` : `status == "opened"` ; `status == "cancelled"` ; `type == "DIRECT_OFFER"` ; deux cartes du côté vendeur ; `rarityTyped == "super_rare"` ; tous les champs de `receiverSide.amounts` à `None` ; des cartes des deux côtés (échange).

- [ ] **Step 4 : Lancer les tests.** `.venv\Scripts\pytest tests/test_parse.py -v` doit ÉCHOUER.

- [ ] **Step 5 : Implémenter `parse.py`.** La carte se trouve dans `senderSide.anyCards`, le prix dans `receiverSide.amounts` (fait (b)). Sur un champ manquant ou nul, renvoyer `None` au lieu de lever une exception.

- [ ] **Step 6 : Relancer toute la suite.** `.venv\Scripts\pytest -v` doit PASSER (les tests de Task 1 compris).

- [ ] **Step 7 : Commit.** `git add sorare_bot tests` puis `git commit -m "feat: parse listings and sales, convert prices to euros"`.

---

### Task 3 : Estimation de la valeur

**Files:**
- Create: `sorare_bot/pricing.py`, `sorare_bot/api.py`, `tests/test_pricing.py`, `tests/test_api.py`

**Interfaces:**
- Consumes : `queries.RECENT_PRICES`, `queries.EXCHANGE_RATE`, `parse.to_eur_cents`, `parse.EthRates` (Tasks 1 et 2).
- Produces :

```python
# pricing.py
LOOKBACK_DAYS = 30; MIN_SALES = 3; MAX_SALES = 20
FEE_RATE = 0.05   # frais de marché Sorare : config.marketFeeRateBasisPoints = 500 (vérifié le 2026-12-01)
def fair_value(prices_eur_cents: list[int], min_sales: int = MIN_SALES) -> int | None   # statistics.median_low
def is_deal(price: int, fair: int, discount: float) -> bool    # price <= fair * (1 - discount)
def margin(price: int, fair: int) -> int                        # round(fair * (1 - FEE_RATE)) - price

# api.py
API_URL = "https://api.sorare.com/graphql"
_last_call: float = 0.0       # time.monotonic() du dernier appel HTTP
class ApiError(Exception): ...
def graphql(query: str, variables: dict, api_key: str | None = None) -> dict   # renvoie "data"
def eth_rates(api_key: str | None = None) -> EthRates   # config.exchangeRate.ethRates, avec lamport converti en int
def recent_prices(player_slug: str, rarity: str, season_year: int, in_season: bool, eth_rates: EthRates | None, api_key: str | None = None) -> list[int]
```

`graphql` commence par attendre que 3 s (sans clé) ou 0,3 s (avec clé) se soient écoulées depuis `_last_call` (avec `time.sleep`), puis met `_last_call` à jour. Un seul worker l'appelle, donc pas besoin de verrou. Elle fait ensuite un POST JSON avec `urllib.request`, l'en-tête `APIKEY` si une clé est donnée et un `User-Agent: sorare-bot`. Sur un 429, elle attend `int(Retry-After)` secondes (5 par défaut) et réessaie, au plus 3 fois. Si la réponse contient `errors`, elle lève `ApiError`.

`recent_prices` envoie `season = season_year`, `eligibility = "IN_SEASON" if in_season else "CLASSIC"` et `from = maintenant - LOOKBACK_DAYS`. Filtrer sur la saison évite qu'une carte classic d'une saison bon marché passe pour une bonne affaire face à la médiane d'une saison plus chère. Elle n'envoie pas `first` (l'ordre de tri de `tokenPrices` n'est pas documenté). Elle convertit chaque montant avec `parse.to_eur_cents(amounts, eth_rates)`, écarte ceux qui donnent `None`, trie par `date` décroissante et garde les `MAX_SALES` premiers. Les ventes passées en ETH sont converties au taux du jour, pas à celui du jour de la vente. `# shortcut: taux du jour pour des ventes jusqu'à 30 jours plus tôt, à revoir si l'ETH bouge fortement.`

- [ ] **Step 1 : Écrire les tests qui doivent échouer** :

```python
def test_fair_value():
    assert fair_value([300, 100, 200]) == 200
    assert fair_value([1, 2, 3, 4]) == 2
    assert fair_value([100, 200]) is None

def test_is_deal_boundary():
    assert is_deal(800, 1000, 0.20) is True
    assert is_deal(801, 1000, 0.20) is False

def test_margin():
    assert margin(800, 1000) == 150
```

  - `test_graphql_paces_calls` : `monkeypatch` de `api._last_call` à `99.0`, de `api.time.monotonic` (renvoie `100.0`), de `api.time.sleep` (enregistre ses arguments) et de `urllib.request.urlopen` (renvoie `{"data": {}}`). Sans clé, `time.sleep` est appelée avec `2.0` (`pytest.approx`). Dans le même état mais avec `api_key="k"`, aucune attente positive.
  - `test_graphql_retries_after_429` : `monkeypatch` de `urllib.request.urlopen`. Le premier appel lève `HTTPError` 429 avec `Retry-After: 0`, le second renvoie `{"data": {"x": 1}}`. Résultat attendu : `{"x": 1}`, avec deux appels.
  - `test_graphql_raises_on_errors` : la réponse `{"errors": [{"message": "boom"}]}` doit lever `ApiError`.
  - `test_recent_prices_keeps_latest_20` : `monkeypatch` de `api.graphql`, qui enregistre ses variables. Il renvoie 25 prix en euros datés d'un jour à l'autre (`eurCents` = 100 × numéro du jour), un prix sans aucune devise remplie, et un prix en `WEI` daté du jour le plus récent (`wei: "10000000000000000"`). Avec `recent_prices("p", "limited", 2024, False, RATES)` (mêmes `RATES` qu'en Task 2), on attend 20 prix en ordre décroissant de date. Le premier vaut `1500` (le prix en ETH converti), et le prix sans devise est écarté. Les variables envoyées doivent contenir `"season": 2024` et `"eligibility": "CLASSIC"`.
  - `test_eth_rates` : `monkeypatch` de `api.graphql`, qui renvoie `{"config": {"exchangeRate": {"ethRates": {"eurCents": 156372, "usdCents": 170772, "gbpCents": 130648, "lamport": "23195796135"}}}}`. `eth_rates()` doit renvoyer `{"eurCents": 156372, "usdCents": 170772, "gbpCents": 130648, "lamport": 23195796135}`.

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_pricing.py tests/test_api.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter `pricing.py` et `api.py`.**
- [ ] **Step 4 : Relancer les tests.** La même commande doit PASSER.
- [ ] **Step 5 : Vérification en direct.** Lancer `.venv\Scripts\python -c "from sorare_bot.api import eth_rates; print(eth_rates())"` : on doit obtenir 4 entiers positifs. Ensuite, prendre dans les fixtures le `player_slug` d'un joueur qui revient souvent (donc très échangé). Avec un petit script jetable, hors du dépôt, appeler `api.graphql` avec une copie de `RECENT_PRICES` qui demande en plus `card { seasonYear }`. Afficher la `date` et le `card.seasonYear` de chaque vente.
  - Tous les `seasonYear` doivent être égaux à la saison demandée. Sinon, l'argument `season` ne fait pas ce qu'on croit : s'arrêter et prévenir Noah.
  - La vente la plus récente doit dater de 2 jours au plus. Sinon, l'API coupe la liste du côté des ventes anciennes : passer `LOOKBACK_DAYS` à 7 et revérifier. Si c'est toujours le cas, s'arrêter et prévenir Noah.
  - Si `tokenPrices` est refusé sans authentification, s'arrêter et prévenir Noah : il faudra alors une clé API.
- [ ] **Step 6 : Commit.** `git commit -m "feat: fair value from recent sales"`.

---

### Task 4 : Stockage SQLite et rapports

**Files:**
- Create: `sorare_bot/store.py`, `tests/test_store.py`

**Interfaces:**
- Consumes : `Listing`, `Sale` (Task 2), `pricing.margin` (Task 3).
- Produces :

```python
def connect(path: str) -> sqlite3.Connection        # check_same_thread=False ; crée les tables si absentes
def save_listing(conn, listing: Listing, seen_at: str) -> bool   # True si nouvelle
def save_sale(conn, sale: Sale, sold_at: str) -> bool
def save_alert(conn, listing: Listing, fair_eur_cents: int, sent_at: str) -> bool
def daily_report(conn) -> list[dict]   # clés : day, rarity, listings, sales, median_minutes_to_sell, hours_covered
def alerts_report(conn) -> dict        # clés : alerts, sold, median_minutes_to_sell, total_margin_eur_cents
def recent_alerts(conn, limit: int = 100) -> list[dict]
# plus récentes d'abord ; clés : offer_id, sent_at, player_name, rarity, season_year, in_season,
# price_eur_cents, fair_eur_cents, margin_eur_cents, card_url, sold (bool), minutes_to_sell (float | None)
```

`connect` ouvre la base avec `check_same_thread=False`, parce que `evaluate` écrit les alertes depuis le thread du worker (Task 5). Elle active aussi `PRAGMA journal_mode=WAL` sur un fichier (pas sur `:memory:`), pour que la page locale puisse lire pendant que le bot écrit.

Tables (clé primaire `offer_id` partout, insertions en `INSERT OR IGNORE`) :
- `listings(offer_id, card_slug, player_slug, player_name, rarity, season_year, in_season, price_eur_cents, seen_at)`
- `sales(offer_id, card_slug, player_slug, rarity, season_year, in_season, price_eur_cents, sold_at)`
- `alerts(offer_id, price_eur_cents, fair_eur_cents, sent_at)`

Le temps de vente est `sold_at - seen_at` pour une même `offer_id`. Le jour est `substr(ts, 1, 10)`, en UTC. `hours_covered` est le nombre d'heures distinctes du jour (`substr(ts, 1, 13)`) où au moins une annonce ou une vente a été reçue, toutes raretés confondues. Le rapport montre ainsi les heures où le bot était éteint ou déconnecté, pour ne pas lire un faux creux dans le volume. Les médianes sont calculées en Python avec `statistics.median`. `total_margin_eur_cents` est la somme de `pricing.margin(price, fair)` sur les alertes vendues. `recent_alerts` joint `alerts` à `listings` (même `offer_id`) pour le joueur, la carte et la saison, et à `sales` pour `sold` et `minutes_to_sell`. `card_url` vaut `https://sorare.com/football/cards/{card_slug}`, et `margin_eur_cents` vaut `pricing.margin(price, fair)`.

- [ ] **Step 1 : Écrire les tests qui doivent échouer** (`connect(":memory:")`) :
  - `test_save_listing_dedupes` : premier appel `True`, second `False`, `SELECT COUNT(*)` vaut 1. Même test pour `save_sale` et `save_alert`.
  - `test_daily_report_counts_and_time_to_sell` : une annonce limited vue à `2026-12-01T10:00:00+00:00` et vendue (même `offer_id`) à `10:30`, plus une annonce rare jamais vendue, vue à `10:05`. Résultat : `[{"day": "2026-12-01", "rarity": "limited", "listings": 1, "sales": 1, "median_minutes_to_sell": 30.0, "hours_covered": 1}, {"day": "2026-12-01", "rarity": "rare", "listings": 1, "sales": 0, "median_minutes_to_sell": None, "hours_covered": 1}]`.
  - `test_alerts_report_counts_sold` : deux alertes, dont une seule (prix 800, valeur 1000) a sa `offer_id` dans `sales` 12 minutes plus tard. Résultat : `alerts == 2`, `sold == 1`, `median_minutes_to_sell == 12.0`, `total_margin_eur_cents == 150`.
  - `test_recent_alerts` : avec les mêmes données, `recent_alerts(conn)` renvoie 2 lignes, la plus récente en premier. La ligne vendue a `sold is True`, `minutes_to_sell == 12.0`, `margin_eur_cents == 150`, le `player_name` de l'annonce et `card_url == "https://sorare.com/football/cards/<slug>"`. L'autre a `sold is False` et `minutes_to_sell is None`. `recent_alerts(conn, limit=1)` renvoie 1 ligne.

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_store.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter `store.py`.**
- [ ] **Step 4 : Relancer les tests.** `.venv\Scripts\pytest tests/test_store.py -v` doit PASSER.
- [ ] **Step 5 : Commit.** `git commit -m "feat: sqlite store and reports"`.

---

### Task 5 : Page locale, boucle principale et rapport

**Files:**
- Create: `sorare_bot/web.py`, `sorare_bot/page.html`, `sorare_bot/bot.py`, `tests/test_web.py`, `tests/test_bot.py`
- Modify: `sorare_bot/__main__.py` (ajoute `run` et `report`)

**Interfaces:**
- Consumes : `cable.stream`, `queries.SUBSCRIPTIONS`, `parse.parse_listing/parse_sale/EthRates`, `api.recent_prices`, `api.eth_rates`, `pricing.*`, `store.*` (dont `recent_alerts`, `daily_report`, `alerts_report`).
- Produces :

```python
# web.py
HOST = "127.0.0.1"; PORT = 8765
def make_server(db_path: str, state: dict, port: int = PORT) -> ThreadingHTTPServer

# bot.py
@dataclass(frozen=True)
class Settings:
    db_path: str = "sorare.db"; api_key: str | None = None; discount: float = 0.20
def load_dotenv(path: str = ".env") -> None        # lignes KEY=VALUE, ignore # et lignes vides, n'écrase pas l'environnement existant
def load_settings(env: Mapping[str, str]) -> Settings   # variables SORARE_API_KEY, DISCOUNT, DB_PATH
def evaluate(listing: Listing, conn, settings: Settings, cache: dict, eth_rates: EthRates | None, prices_fn=api.recent_prices, now=time.time) -> bool  # True si nouvelle alerte enregistrée
async def run(settings: Settings) -> None
def print_report(conn) -> None
```

**Serveur (`web.py`).** Il écoute sur `127.0.0.1` uniquement. Sa classe de serveur met `allow_reuse_address = False` : sous Windows, la valeur par défaut de `HTTPServer` laisserait un deuxième bot s'attacher au même port sans erreur. Routes, toutes en `GET` :
- `/` renvoie `page.html` (`Content-Type: text/html; charset=utf-8`) ;
- `/api/alerts` renvoie `store.recent_alerts(conn)` en JSON ;
- `/api/status` renvoie `{"daily": daily_report, "alerts": alerts_report, "last_event_at": state.get("last_event_at"), "connected": bool}`. `connected` est vrai si `last_event_at` date de moins de 300 s ;
- tout autre chemin renvoie 404.

Chaque requête ouvre sa propre connexion SQLite (`sqlite3.connect(db_path)`) et la ferme. Les réponses ne contiennent aucun en-tête CORS.

**Page (`page.html`).** Un seul fichier HTML, CSS et JavaScript, sans framework, sans build et sans ressource externe. Les textes en français. Elle est sobre et lisible, sur une colonne, et suit le thème clair ou sombre de Windows (`prefers-color-scheme`). Les euros sont formatés avec `Intl.NumberFormat("fr-FR", {style: "currency", currency: "EUR"})`. Elle contient :
- **En-tête** : « Sorare bot », un point vert « connecté » ou rouge « déconnecté » (d'après `connected`), et le nombre d'annonces et de ventes du jour (somme des lignes `daily` du jour).
- **Alertes**, de la plus récente à la plus ancienne. Pour chacune : l'heure locale (HH:MM) ; « {joueur} · {Rareté} {saison} » suivi de « · in season » si besoin ; « Prix : {prix} · Valeur estimée : {valeur} (-{pct} %) » ; « Marge théorique après frais : {marge} » ; un lien « Ouvrir la carte ↗ » vers `card_url` (`target="_blank" rel="noopener"`) ; et un badge « vendue en {n} min » si `sold`.
- **Rapport** : un tableau par jour et par rareté (colonnes « jour », « rareté », « annonces », « ventes », « temps de vente médian », « heures couvertes »), puis le résumé des alertes (« alertes », « vendues », « temps de vente médian », « marge théorique totale »).
- **Mises à jour** : `/api/alerts` toutes les 5 s, `/api/status` toutes les 30 s.
- **Notifications Windows** : un bouton « Activer les notifications » appelle `Notification.requestPermission()`. Quand un sondage ramène une alerte dont l'`offer_id` n'avait pas encore été vue, la page crée une `Notification`. Titre : « {joueur} · {Rareté} {saison} ». Texte : « {prix} · valeur {valeur} (-{pct} %) ». Un clic sur la notification ouvre `card_url`. Au premier chargement, les alertes déjà présentes ne déclenchent pas de notification.
- **Sécurité** : tout texte venant de Sorare (nom de joueur, slug) est inséré avec `textContent` ou `setAttribute`, jamais avec `innerHTML`.

**Boucle (`bot.run`).** Elle ouvre la base avec `connect(db_path)` et crée `state = {}`. Elle crée le serveur avec `web.make_server(db_path, state)`. Si le port est déjà pris (`OSError`), elle logue « Le port 8765 est déjà utilisé : le bot tourne peut-être déjà. » et s'arrête. Sinon, elle lance `serve_forever` dans un thread daemon, puis ouvre `http://localhost:8765` avec `webbrowser.open`.

Les taux de change vivent dans `state["eth_rates"]` (au départ `None`). Une tâche de fond appelle `asyncio.to_thread(api.eth_rates, api_key)` tout de suite, puis toutes les heures. En cas d'échec, elle logue, garde les anciens taux et réessaie 60 s plus tard. Tant qu'aucun taux n'est connu, seuls les prix en euros sont lus.

Elle consomme ensuite `stream(SUBSCRIPTIONS, api_key=…)` et, à chaque trame, met `state["last_event_at"]` à l'heure UTC ISO :
- `OnListing` : `parse_listing(data, state["eth_rates"])`, puis `save_listing`. Si l'annonce est nouvelle, elle part dans une `asyncio.Queue`.
- `OnOffer` : `parse_sale(data, state["eth_rates"])`, puis `save_sale`.

Un worker unique sort les annonces de la file et appelle `asyncio.to_thread(evaluate, …, state["eth_rates"])` aussitôt (`evaluate` transmet ces taux à `prices_fn`), sans attente de son côté : l'espacement des appels est fait dans `api.graphql` et ne concerne que les vrais appels. Toute exception dans `evaluate` est loguée avec le slug de la carte, et le worker continue.

`evaluate` met les prix en cache par `(player_slug, rarity, season_year, in_season)` pendant 6 h. Elle n'enregistre une alerte que si `fair_value` n'est pas `None`, que `is_deal` est vrai et que `save_alert` renvoie `True` (pas d'alerte en double). Elle logue alors une ligne : joueur, prix, valeur, lien. `print_report` affiche `daily_report` sous forme de tableau texte, avec la colonne « heures couvertes », puis le résumé `alerts_report` en euros.

- [ ] **Step 1 : Écrire les tests qui doivent échouer.**

`tests/test_web.py` (base SQLite dans `tmp_path`, serveur lancé avec `port=0` dans un thread, puis arrêté) :
  - `test_index_served` : `GET /` renvoie 200, un `Content-Type` qui commence par `text/html`, et un corps qui contient « Sorare bot ».
  - `test_api_alerts` : une annonce et son alerte en base. `GET /api/alerts` renvoie une liste JSON d'un élément, avec le bon `player_name` et le bon `card_url`.
  - `test_api_status` : avec `state = {"last_event_at": <maintenant>}`, la réponse a les clés `daily`, `alerts`, `last_event_at`, et `connected is True`. Avec `state = {}`, `connected is False`.
  - `test_unknown_path_404` : `GET /nope` renvoie 404.
  - `test_server_listens_on_localhost_only` : `server.server_address[0] == "127.0.0.1"`.
  - `test_second_server_on_same_port_fails` : un deuxième `make_server` sur le port du premier lève `OSError`.

`tests/test_bot.py` (`connect(":memory:")`, `eth_rates = RATES` comme en Task 2, et un faux `prices_fn` qui enregistre ses appels et accepte la même signature que `api.recent_prices`) :
  - `test_evaluate_alerts_once` : annonce à 700 cents, `prices_fn` renvoie `[1000] * 5`. Le premier `evaluate` renvoie `True`, le second sur la même annonce renvoie `False`, et la table `alerts` contient une seule ligne.
  - `test_evaluate_in_worker_thread` : la connexion est ouverte dans le thread principal, puis `asyncio.run(asyncio.to_thread(evaluate, listing, conn, …))` doit renvoyer `True`, sans `sqlite3.ProgrammingError`.
  - `test_evaluate_no_alert_when_few_sales` : `prices_fn` renvoie `[1000, 1000]`. Résultat : `False`, table `alerts` vide.
  - `test_evaluate_uses_cache` : deux annonces avec le même joueur, la même rareté, la même saison et la même éligibilité donnent un seul appel à `prices_fn`. Une annonce du même joueur dans une autre saison donne un deuxième appel. Avec `now` avancé de 6 h + 1 s, la première combinaison provoque un nouvel appel.
  - `test_load_settings` : `{}` donne les valeurs par défaut. `{"DISCOUNT": "0.3", "SORARE_API_KEY": "k"}` donne `discount == 0.3` et `api_key == "k"`.

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_web.py tests/test_bot.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter `web.py`, `page.html` et `bot.py`, puis brancher `run` et `report` dans `__main__.py`** (`load_dotenv()` puis `load_settings(os.environ)`).
- [ ] **Step 4 : Lancer toute la suite.** `.venv\Scripts\pytest -v` doit PASSER entièrement.
- [ ] **Step 5 : Test de fumée en direct.** Si Noah a créé une clé API, il la colle lui-même dans `.env` ; ne jamais l'afficher.
  - Lancer `$env:DISCOUNT="-0.5"; .venv\Scripts\python -m sorare_bot run` pendant environ 2 minutes. Avec cette remise négative, presque toutes les annonces déclenchent une alerte. Le navigateur doit s'ouvrir sur `http://localhost:8765`. Dans un autre terminal, `Invoke-RestMethod http://127.0.0.1:8765/api/alerts` doit renvoyer au moins une alerte, et `Invoke-RestMethod http://127.0.0.1:8765/api/status` doit renvoyer `connected = True`.
  - Pendant que le bot tourne, en lancer un deuxième : il doit afficher le message « port déjà utilisé » et s'arrêter.
  - Arrêter (Ctrl+C). Lancer `Remove-Item Env:DISCOUNT` (sinon la remise de -0,5 reste active dans la session PowerShell), et supprimer `sorare.db`.
  - Relancer `.venv\Scripts\python -m sorare_bot run` pendant 15 minutes. `.venv\Scripts\python -m sorare_bot report` doit alors montrer au moins une ligne avec `listings > 0`.
  - Le contrôle visuel de la page et de la notification Windows est fait par Noah à la fin.
- [ ] **Step 6 : Commit.** `git commit -m "feat: local alerts page, run loop and report"`.

---

### Task 6 : Évaluer d'abord les annonces récentes, jeter celles qui ont trop attendu

Pourquoi : le test de fumée de la Task 5 a mesuré environ 186 annonces par minute, et un temps de vente médian de 1,1 min en Limited. Sans clé API, le bot ne peut chercher que 20 prix par minute. Avec la file FIFO de la Task 5, les annonces s'accumulent et sont évaluées de plus en plus tard : les alertes arrivent quand la carte est déjà vendue, et la mémoire grossit sans limite.

**Files:**
- Modify: `sorare_bot/bot.py`, `sorare_bot/web.py`, `sorare_bot/page.html`, `tests/test_bot.py`, `tests/test_web.py`

**Interfaces:**
- Consumes : `bot.run`, `bot.evaluate`, `web.make_server` (Task 5).
- Produces (`bot.py`) :

```python
MAX_LISTING_AGE_SECONDS = 120
MAX_QUEUE = 1000

class FreshQueue:
    """Annonces à évaluer : la plus récente d'abord ; trop anciennes ou en surplus, jetées."""
    skipped: int                                   # annonces jetées depuis le démarrage
    def __init__(self, max_age: float = MAX_LISTING_AGE_SECONDS, maxlen: int = MAX_QUEUE, clock=time.monotonic) -> None
    def put(self, listing: Listing) -> None        # non bloquant ; si la file est pleine, la plus ancienne est jetée (skipped += 1)
    async def get(self) -> Listing                 # attend une annonce ; renvoie la plus récente encore fraîche ; jette (skipped += 1) celles plus vieilles que max_age
```

`FreshQueue` repose sur un `collections.deque(maxlen=maxlen)` de paires `(clock(), listing)` et un `asyncio.Event` qui réveille `get`. Elle ajoute à droite et retire à droite, donc la plus récente sort en premier. L'âge se mesure depuis le `put`.

Dans `run`, `FreshQueue` remplace `asyncio.Queue`. Après chaque `get`, le worker écrit `state["skipped"] = queue.skipped`. Au plus une fois par minute, et seulement si le compteur a augmenté, il logue : « {n} annonces ignorées depuis le démarrage (évaluées trop tard). Une clé API (SORARE_API_KEY) augmente la capacité. »

`/api/status` ajoute la clé `"skipped": state.get("skipped", 0)`. Quand ce nombre est positif, l'en-tête de la page affiche « {n} annonces non évaluées (attente > 2 min) », en texte discret (`--muted`).

- [ ] **Step 1 : Écrire les tests qui doivent échouer** (horloge factice : une liste dont on change la valeur) :
  - `test_fresh_queue_newest_first` : `put` a, b, c au même instant. Trois `get` renvoient c, b, a.
  - `test_fresh_queue_drops_stale` : `max_age=120`. `put(a)` à t=0, `put(b)` à t=100, horloge à 200. `get` renvoie b (âge 100). Ensuite `skipped == 0`, puisque a n'a pas encore été examinée. Le `get` suivant jette a (âge 200), donc `skipped == 1`, puis attend. On le vérifie avec `asyncio.wait_for(q.get(), 0.05)`, qui doit lever `TimeoutError`.
  - `test_fresh_queue_bounded` : `maxlen=2`. `put` a, b, c donne `skipped == 1`, puis `get` renvoie c, puis b.
  - `test_fresh_queue_get_waits_for_put` : un `get` lancé sur une file vide se termine dès qu'un `put` arrive, et renvoie l'annonce.
  - Dans `tests/test_web.py`, `test_api_status` vérifie aussi `"skipped"` : `0` par défaut, et `7` quand `state["skipped"] = 7`.
- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_bot.py tests/test_web.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter** `FreshQueue`, son branchement dans `run`, le log, la clé `skipped` et la ligne de la page.
- [ ] **Step 4 : Lancer toute la suite.** `.venv\Scripts\pytest -v` doit PASSER entièrement.
- [ ] **Step 5 : Test de fumée en direct, sans clé API, pendant 5 minutes** (`DISCOUNT` à sa valeur par défaut ; supprimer `sorare.db*` avant et après). Pendant le run, `/api/status` doit montrer un `skipped` qui augmente. Après le run, une requête SQLite sur `alerts` jointe à `listings` doit montrer que pour chaque alerte, `sent_at - seen_at` vaut au plus 120 s (donner le maximum). Aucun processus du bot ne doit rester lancé.
- [ ] **Step 6 : Commit.** `git commit -m "fix: evaluate newest listings first, drop stale ones"`.

---

### Task 7 : Ne compter que les reventes entre joueurs, et lire le prix plancher

Pourquoi : Noah a constaté beaucoup trop d'alertes. Le diagnostic du 2026-12-01 montre que `tokenPrices` mélange les reventes entre joueurs (`TokenOffer` de type `SINGLE_SALE_OFFER`) avec les ventes de cartes neuves par Sorare (`TokenPrimaryOffer`, `TokenAuction`), 3 à 6 fois plus chères. Exemples : Asier Osambela Limited 2026 se revend 0,45 € en médiane, mais le bot l'estimait à 1,80 € ; Thiago Cruz Rare 2026 se revend 1,89 €, estimé à 4,86 €. De plus, une carte ne se revend jamais plus cher que l'annonce concurrente la moins chère (le « plancher »), que le bot ne regardait pas.

Faits vérifiés en direct, sans clé API :
- `tokenPrices { deal { __typename ... on TokenOffer { type } } }` donne le type de chaque vente.
- `searchCards(onSaleOnly: true, page: 1, pageSize: 3, sorts: [{field: "price", direction: ASC}], filters: [...])` renvoie les cartes en vente, de la moins chère à la plus chère. Les filtres acceptés sont `player.slug`, `rarity`, `season` (en `stringValue`, par exemple `"2026"`) et `sale.type` (`"SingleSaleOffer"`, pour exclure les enchères). `page` commence à 1. `sale.price` n'est pas en centimes d'euro : le montant exact se lit dans `card.liveSingleSaleOffer.receiverSide.amounts`.

**Files:**
- Modify: `sorare_bot/queries.py`, `sorare_bot/api.py`, `tests/test_api.py`

**Interfaces:**
- `queries.RECENT_PRICES` demande en plus `deal { __typename ... on TokenOffer { type } }` dans chaque `tokenPrices`.
- Nouvelle constante `queries.FLOOR_LISTINGS` (profondeur 7, la limite anonyme) :

```graphql
query FloorListings($playerSlug: String!, $rarity: String!, $season: String!) {
  searchCards(onSaleOnly: true, page: 1, pageSize: 3, sorts: [{field: "price", direction: ASC}], filters: [
    {field: "player.slug", operator: EQUAL, values: [{stringValue: $playerSlug}]},
    {field: "rarity", operator: EQUAL, values: [{stringValue: $rarity}]},
    {field: "season", operator: EQUAL, values: [{stringValue: $season}]},
    {field: "sale.type", operator: EQUAL, values: [{stringValue: "SingleSaleOffer"}]}
  ]) {
    hits { slug card { liveSingleSaleOffer { id receiverSide { amounts { eurCents usdCents gbpCents wei lamport referenceCurrency } } } } }
  }
}
```

- `api.recent_prices(...)` garde sa signature, mais n'utilise plus que les entrées dont `deal.__typename == "TokenOffer"` et `deal.type == "SINGLE_SALE_OFFER"`.
- Nouvelle fonction : `api.floor_price(player_slug: str, rarity: str, season_year: int, exclude_offer_id: str, eth_rates: EthRates | None, api_key: str | None = None) -> int | None`. Elle envoie `season = str(season_year)`. Elle renvoie le prix en centimes d'euro du premier résultat dont `liveSingleSaleOffer` n'est pas nul, dont l'`id` est différent de `exclude_offer_id`, et dont `to_eur_cents` donne une valeur. Sinon, `None`.

- [ ] **Step 1 : Écrire les tests qui doivent échouer** (dans `tests/test_api.py`, avec `api.graphql` remplacé par `monkeypatch`) :
  - `test_recent_prices_keeps_only_resales` : les entrées `TokenPrimaryOffer`, `TokenAuction` et `TokenOffer`/`SINGLE_BUY_OFFER` sont écartées ; seules les `TokenOffer`/`SINGLE_SALE_OFFER` restent. Adapter `test_recent_prices_keeps_latest_20` pour que ses entrées portent `deal: {"__typename": "TokenOffer", "type": "SINGLE_SALE_OFFER"}`.
  - `test_floor_price_skips_own_offer` : les résultats sont [notre offre à 200, une autre à 250, une à 300]. `floor_price(..., exclude_offer_id=<notre id>, ...)` doit renvoyer 250. Les variables envoyées doivent contenir `"season": "2026"`.
  - `test_floor_price_skips_null_offer_and_none` : un résultat avec `liveSingleSaleOffer: None`, puis un à 400. Le résultat doit être 400. Une liste vide doit donner `None`.
- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_api.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter** les changements de `queries.py` et de `api.py`.
- [ ] **Step 4 : Lancer toute la suite.** `.venv\Scripts\pytest -v` doit PASSER.
- [ ] **Step 5 : Vérification en direct**, avec un script jetable hors du dépôt, pour `giulian-biancone:limited:2026`, `thiago-cruz-fernandez:rare:2026` et `asier-osambela-larraya:limited:2026`. Afficher le nombre de reventes, `fair_value(recent_prices(...))` et `floor_price(...)` (avec un `exclude_offer_id` bidon). Attendu : les médianes doivent être proches des prix de revente du diagnostic (~4 €, ~1,9 €, ~0,45 €), et le plancher doit être un prix plausible.
- [ ] **Step 6 : Commit.** `git commit -m "fix: value cards from player resales only, read live floor price"`.

---

### Task 8 : Nouvelle règle d'alerte (marge nette réelle) et page

Une alerte n'est déclenchée que si la carte peut vraiment être revendue avec un bénéfice. Le prix de revente estimé est `min(médiane des reventes, plancher des autres annonces)`, parce qu'on ne revend pas plus cher que la concurrence. La marge nette est `pricing.margin(prix, revente estimée)`, frais de 5 % déduits. L'alerte exige à la fois une marge nette d'au moins `MIN_MARGIN_EUR` (1,00 € par défaut) et d'au moins `MIN_MARGIN_PCT` du prix d'achat (15 % par défaut). Elle exige aussi au moins `MIN_SALES` (3) reventes sur 30 jours : sinon, la carte ne se revend pas assez souvent.

**Files:**
- Modify: `sorare_bot/pricing.py`, `sorare_bot/store.py`, `sorare_bot/bot.py`, `sorare_bot/page.html`, `.env.example`, `tests/test_pricing.py`, `tests/test_store.py`, `tests/test_bot.py`, `tests/test_web.py`

**Interfaces:**
- `pricing.is_deal(price: int, resale: int, min_margin_cents: int, min_margin_pct: float) -> bool` vaut `margin(price, resale) >= min_margin_cents and margin(price, resale) >= price * min_margin_pct`. Elle remplace l'ancienne `is_deal(price, fair, discount)`.
- `Settings` : on enlève `discount` et on ajoute `min_margin_cents: int = 100` et `min_margin_pct: float = 0.15`. `load_settings` lit `MIN_MARGIN_EUR` (en euros, converti en centimes) et `MIN_MARGIN_PCT` ; `DISCOUNT` n'est plus lu. `.env.example` est mis à jour avec des commentaires en français.
- `evaluate(listing, conn, settings, cache, eth_rates, prices_fn=api.recent_prices, floor_fn=api.floor_price, now=time.time) -> bool` :
  1. Calculer `median = fair_value(prix des reventes)`, avec le cache de 6 h existant. Si `median` est `None`, renvoyer `False`.
  2. Si `is_deal(price, median, …)` est faux, renvoyer `False`, sans appeler `floor_fn`. Ça économise les appels à l'API.
  3. Appeler `floor = floor_fn(player_slug, rarity, season_year, listing.offer_id, eth_rates, api_key=…)`. Cet appel n'est pas mis en cache.
  4. Calculer `resale = min(median, floor)` si `floor` existe, sinon `median`. Si `is_deal(price, resale, …)` est faux, renvoyer `False`.
  5. `save_alert(conn, listing, resale, median, floor, sent_at)`. Le log indique le prix, la revente estimée, le plancher, la médiane, la marge nette et le lien.
- `store` :
  - `save_alert(conn, listing, resale_eur_cents: int, median_eur_cents: int, floor_eur_cents: int | None, sent_at: str) -> bool`. La table `alerts` gagne les colonnes `median_eur_cents INTEGER` et `floor_eur_cents INTEGER` (nullable), et `fair_eur_cents` contient la revente estimée.
  - **Migration** dans `connect` avec `PRAGMA user_version` : si la version est inférieure à 1, faire `DROP TABLE IF EXISTS alerts`, recréer la table, puis passer `user_version` à 1. Les anciennes alertes étaient fausses ; `listings` et `sales` sont conservées.
  - `recent_alerts` ajoute les clés `median_eur_cents` et `floor_eur_cents`.
- `page.html`, pour chaque alerte :
  - « Prix : {prix} · Revente estimée : {revente} » ;
  - « Moins chère ailleurs : {plancher ou "aucune"} · Médiane des reventes : {médiane} » ;
  - « Marge nette après frais : {marge} (+{pct} % du prix) ».
  
  La notification affiche « {prix} → revente {revente} · marge {marge} ». Garder le style existant, `textContent` et un contraste d'au moins 4,5:1.

- [ ] **Step 1 : Écrire les tests qui doivent échouer** :
  - `test_is_deal_net_margin` : `is_deal(700, 1000, 100, 0.15)` est vrai (marge 250). `is_deal(800, 1000, 200, 0.15)` est faux (marge 150 < 200). `is_deal(40, 100, 0, 0.15)` est vrai (marge 55 ≥ 6). `is_deal(90, 100, 0, 0.15)` est faux (marge 5 < 13,5).
  - `test_evaluate_uses_floor_when_lower` : prix 300, médiane 1000, plancher 320. Pas d'alerte, puisque la marge vaut 304 - 300 = 4. `floor_fn` est appelée une fois.
  - `test_evaluate_alerts_with_real_margin` : prix 300, médiane 1000, plancher 900. L'alerte est enregistrée avec `fair = 900`, `median = 1000` et `floor = 900`.
  - `test_evaluate_skips_floor_call_when_median_not_a_deal` : prix 990, médiane 1000. Pas d'alerte, et `floor_fn` n'est jamais appelée.
  - `test_evaluate_no_floor_uses_median` : prix 300, médiane 1000, `floor_fn` renvoie `None`. L'alerte est enregistrée avec `fair = 1000` et `floor = None`.
  - `test_migration_drops_old_alerts_keeps_listings` : on crée une base fichier avec l'ancien schéma (table `alerts` sans les nouvelles colonnes, une alerte et une annonce, `user_version` à 0). Après `connect`, `alerts` est vide et accepte le nouveau `save_alert`, `listings` contient toujours l'annonce, et `user_version` vaut 1.
  - Adapter les tests existants qui utilisent `discount` ou l'ancien `save_alert`, ainsi que `test_load_settings` : `{"MIN_MARGIN_EUR": "2.5", "MIN_MARGIN_PCT": "0.3"}` donne `min_margin_cents == 250` et `min_margin_pct == 0.3`.
- [ ] **Step 2 : Lancer les tests.** Ils doivent ÉCHOUER.
- [ ] **Step 3 : Implémenter.**
- [ ] **Step 4 : Lancer toute la suite.** `.venv\Scripts\pytest -v` doit PASSER.
- [ ] **Step 5 : Test de fumée en direct de 10 minutes**, avec `$env:DB_PATH="smoke.db"` (ne jamais toucher à `sorare.db`, qui appartient à Noah), sans clé API et avec les valeurs par défaut. Ensuite, supprimer `smoke.db*` et `Remove-Item Env:DB_PATH`. Rapporter le nombre d'annonces et d'alertes, et pour chaque alerte (au plus 10) : le prix, la médiane, le plancher, la revente estimée et la marge. Vérifier à la main, avec une requête `floor_price` relancée, qu'au moins une alerte avait un vrai plancher plus haut.
- [ ] **Step 6 : Commit.** `git commit -m "feat: alert only on real net margin vs resales and live floor"`.

**Corrections issues de la relecture du 2026-12-01 (points 2 à 5), à faire dans la même tâche :**

- **Un watchdog par flux** (`sorare_bot/cable.py`, `tests/test_cable.py`). `stream` garde une heure de dernière donnée par abonnement (un `dict` nom → `loop.time()`, initialisé à la connexion). Il se reconnecte dès que l'un des abonnements est resté sans trame `data` pendant `idle_timeout`. Aujourd'hui, les ventes remettent à zéro le compteur commun, et le flux des annonces peut s'arrêter sans que personne ne le voie. Test `test_stream_reconnects_when_one_feed_is_silent` : le serveur local confirme les deux abonnements, puis n'envoie des données que pour `OnOffer`, toutes les 0,05 s. Avec `idle_timeout=0.3` et `min_backoff=0.01`, on consomme sous `asyncio.wait_for(..., 1.5)`, et le serveur doit avoir vu au moins 2 connexions. Les tests existants de `test_cable.py` doivent toujours passer.
- **Ignorer les fichiers annexes de la base** (`.gitignore`) : ajouter `*.db-*`, pour `sorare.db-wal` et `sorare.db-shm` créés par le mode WAL.
- **Supprimer le log des annonces hors euro** (`sorare_bot/bot.py`, dans `run`) : le bloc qui relit `referenceCurrency` dans le message brut et logue « Annonce hors EUR enregistrée » pour chaque annonce, soit environ 54 lignes par minute. Après `save_listing`, il ne reste que `queue.put(listing)`.
- **Une seule définition de l'adresse des cartes** : `bot.py` n'a plus sa propre constante `_CARD_URL_PREFIX`. Il utilise celle de `store.py` (renommée `CARD_URL_PREFIX`, sans tiret bas, puisqu'elle est partagée).

Fichiers en plus pour la Task 8 : `sorare_bot/cable.py`, `tests/test_cable.py`, `.gitignore`.

---

### Task 9 : README et description du dépôt

**Files:**
- Create: `README.md`

Un README en français, pour Noah et pour quelqu'un qui découvre le projet :
- ce que fait le bot et ce qu'il ne fait pas (lecture seule, pas d'achat automatique) ;
- comment il décide qu'une carte est une affaire : reventes entre joueurs uniquement, plancher des autres annonces, marge nette après 5 % de frais, liquidité minimale ;
- installation (Python 3.12, `venv`, `pip install -e .[dev]`) et configuration avec `.env` (`SORARE_API_KEY`, `MIN_MARGIN_EUR`, `MIN_MARGIN_PCT`, `DB_PATH`) ;
- utilisation : `run` (page `http://localhost:8765`, notifications), `report`, `capture` ;
- un schéma simple du fonctionnement (texte ou Mermaid) : websocket, base SQLite, évaluation, page ;
- limites connues : capacité sans clé API, taux de change du jour, pas de prise en compte du niveau ou du numéro de série de la carte ;
- structure des fichiers, et comment lancer les tests.

Tout ce qui est écrit doit être vérifié dans le code : aucune fonctionnalité inventée. Commit : `git commit -m "docs: README"`.

---

## Après le plan (hors code)

- Créer la clé API sur `sorare.com/settings/developer` si ce n'est pas fait : sans elle, le bot ne peut évaluer que 20 nouveaux joueurs par minute.
- Lancer `python -m sorare_bot run`. La page `http://localhost:8765` s'ouvre : cliquer une fois sur « Activer les notifications ».
- Laisser tourner environ 7 jours. Le PC doit rester allumé et ne pas se mettre en veille. Après un réveil, le bot se reconnecte tout seul, et la colonne « heures couvertes » montre les trous.
- La page (ou `python -m sorare_bot report`) donne alors le volume réel par jour et par rareté, le temps de vente des annonces, et ce qu'auraient rapporté les alertes. C'est sur ces chiffres que se décide la phase 2 (achat et revente automatiques).

## Hors périmètre (volontairement)

L'achat et la vente automatiques, ainsi que toute signature de transaction (Base/Solana). Les notifications sur téléphone (Telegram ou autre) et l'accès à la page depuis un autre appareil. Les enchères (`tokenAuctionWasUpdated`). Les autres sports et raretés. Un modèle de prix tenant compte des blessures, de la forme, du club, du niveau de la carte ou de son numéro de série. Le lancement automatique au démarrage de Windows.
