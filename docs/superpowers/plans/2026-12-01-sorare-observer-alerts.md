# Observateur de marché Sorare + alertes : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un programme Python qui tourne sur le PC de Noah et fait deux choses. Il enregistre toutes les mises en vente et ventes de cartes foot Limited et Rare. Il envoie une alerte Telegram quand une carte est mise en vente nettement sous sa valeur estimée. Il n'achète rien.

**Architecture:** Une connexion websocket (ActionCable) à Sorare porte deux abonnements GraphQL : les nouvelles mises en vente (`anyCardWasUpdated`) et les offres acceptées (`tokenOfferWasUpdated`). Chaque événement est enregistré dans une base SQLite locale. Les nouvelles annonces passent ensuite par un worker qui estime la valeur de la carte : c'est la médiane des ventes récentes du même joueur, de la même rareté, de la même saison et de la même éligibilité (in-season ou classic), obtenue avec la requête HTTP `tokenPrices`. Si le prix demandé est assez bas, le worker envoie l'alerte. Une commande `report` sort ensuite les volumes par jour et le résultat des alertes simulées.

**Tech Stack:** Python 3.12, `websockets` (seule dépendance d'exécution), `sqlite3`, `urllib` et `statistics` de la bibliothèque standard, `pytest`.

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

## Global Constraints

- Python ≥ 3.12. Une seule dépendance d'exécution : `websockets>=14` (le paramètre `additional_headers` de `websockets.connect` date de la version 14). En dev : `pytest`. Pas de `python-dotenv`, pas de `gql`, pas de `httpx`.
- Lecture seule : aucune mutation GraphQL, aucun mot de passe Sorare, aucun JWT, aucune clé de wallet. Les seuls secrets sont `SORARE_API_KEY` (facultatif mais recommandé), `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID`. Ils vivent dans `.env`, qui est gitignoré, et n'apparaissent jamais dans un log.
- Le programme ne contacte que `api.sorare.com`, `ws.sorare.com` et `api.telegram.org`.
- Filtre de marché : `sports: [FOOTBALL]`, `rarities: [limited, rare]`.
- Tous les prix sont stockés en entiers, en centimes d'euro (`eurCents`). Les horodatages sont en ISO 8601 UTC et mesurés à la réception.
- Une erreur réseau (Sorare ou Telegram) n'arrête jamais le bot : on la logue et on continue.
- Valeurs par défaut : `DISCOUNT=0.20`, `MIN_SALES=3`, `LOOKBACK_DAYS=30`, 20 ventes au plus dans la médiane, cache des prix 6 h, reconnexion après 300 s sans donnée, attente entre deux reconnexions de 5 s doublée jusqu'à 60 s, `FEE_RATE=0.05`. Écart minimal entre deux appels HTTP à l'API : 3 s sans clé, 0,3 s avec clé. Cet écart ne s'applique qu'aux vrais appels, pas aux prix servis par le cache.
- Texte vu par Noah (alertes, rapport) : en français.

## Review Focus

1. **Websocket muette** : la connexion reste ouverte et les pings continuent, mais plus aucune donnée n'arrive. Le bot doit se reconnecter et se réabonner seul. Test : Task 1, `test_stream_reconnects_when_no_data`.
2. **Rafale d'annonces** : le bot n'espace que ses vrais appels à l'API, et sur un 429 il attend la durée de `Retry-After` puis réessaie. Il ne prend pas de retard sur les prix déjà en cache et ne perd pas d'annonce en silence. Tests : Task 3, `test_graphql_paces_calls` et `test_graphql_retries_after_429`.
3. **Doublons** : une même offre reçue deux fois (après une reconnexion par exemple) donne une seule ligne et une seule alerte. Tests : Task 4 `test_save_listing_dedupes`, Task 5 `test_evaluate_alerts_once`.
4. **Offres qui ne sont pas des ventes simples** : lots de plusieurs cartes, échanges directs, `eurCents` nul, Super Rare. Elles sont ignorées et ne faussent jamais les volumes ou les prix. Test : Task 2, `test_parse_sale_ignores_non_simple_sales`.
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
  store.py                SQLite : tables, insertions dédupliquées, rapports
  notify.py               format_alert + envoi Telegram (ou console)
  bot.py                  settings, evaluate, boucle run
tests/
  fixtures/               payloads réels capturés en Task 1 + README.md des faits observés
  test_cable.py  test_parse.py  test_pricing.py  test_api.py  test_store.py  test_bot.py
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

- [ ] **Step 1 : Scaffold.** `pyproject.toml` : `requires-python = ">=3.12"`, `dependencies = ["websockets>=14"]`, extra `dev = ["pytest"]`, `[tool.pytest.ini_options] testpaths = ["tests"]`. `.env.example` contient `SORARE_API_KEY=`, `TELEGRAM_BOT_TOKEN=`, `TELEGRAM_CHAT_ID=`, `DISCOUNT=0.20` et `DB_PATH=sorare.db`, chacun avec une ligne de commentaire en français qui dit où obtenir la valeur. Pour `SORARE_API_KEY` : « recommandé : sans clé, le bot est limité à 20 appels par minute ; à créer sur sorare.com/settings/developer ». Pour Telegram : @BotFather, puis `getUpdates` pour le chat id. Ensuite : `python -m venv .venv` et `.venv\Scripts\pip install -e .[dev]`.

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

On demande les deux côtés de l'offre (montants et cartes) parce que l'ordre vendeur/acheteur d'une `SINGLE_SALE_OFFER` doit être confirmé en Step 8.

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

### Task 2 : Parser les payloads en annonces et ventes

**Files:**
- Create: `sorare_bot/parse.py`, `tests/test_parse.py`

**Interfaces:**
- Consumes : fixtures et faits de `tests/fixtures/README.md` (Task 1).
- Produces :

```python
@dataclass(frozen=True)
class Listing:
    offer_id: str; card_slug: str; player_slug: str; player_name: str
    rarity: str; season_year: int; in_season: bool; price_eur_cents: int

@dataclass(frozen=True)
class Sale:
    offer_id: str; card_slug: str; player_slug: str
    rarity: str; season_year: int; in_season: bool; price_eur_cents: int

RARITIES = {"limited", "rare"}
ACCEPTED_STATUS: str          # valeur observée au fait (a) de Task 1
def parse_listing(data: dict) -> Listing | None   # data = result.data de OnListing
def parse_sale(data: dict) -> Sale | None         # data = result.data de OnOffer
```

`offer_id` contient la clé d'offre retenue au fait (d), la même pour la mise en vente et pour la vente.

- [ ] **Step 1 : Écrire les tests qui doivent échouer** :
  - `test_parse_listing_from_fixture` : pour chaque `OnListing_*.json`, `parse_listing` renvoie soit `None`, soit un `Listing` avec `rarity in RARITIES`, `price_eur_cents > 0` et `offer_id != ""`. Au moins un fichier doit donner un `Listing`.
  - `test_parse_listing_ignores_card_without_live_offer` : on copie une fixture et on met `liveSingleSaleOffer` à `None`, ce qui doit donner `None`.
  - `test_parse_sale_from_accepted_fixture` : la fixture d'offre acceptée notée dans le README donne un `Sale` avec `price_eur_cents > 0`. Son `card_slug` doit être celui de la carte vendue.
  - `test_parse_sale_ignores_non_simple_sales` : partir de cette même fixture et la modifier. Chacun des cas suivants doit donner `None` : `status` différent de `ACCEPTED_STATUS` ; `type == "DIRECT_OFFER"` ; deux cartes du côté vendeur ; `rarityTyped == "super_rare"` ; `eurCents` à `None` ; des cartes des deux côtés (échange).

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_parse.py -v` doit ÉCHOUER.

- [ ] **Step 3 : Implémenter `parse.py`.** Prendre le côté carte et le côté prix décrits au fait (b). Sur un champ manquant ou nul, renvoyer `None` au lieu de lever une exception.

- [ ] **Step 4 : Relancer les tests.** `.venv\Scripts\pytest tests/test_parse.py -v` doit PASSER.

- [ ] **Step 5 : Commit.** `git commit -m "feat: parse listings and sales"`.

---

### Task 3 : Estimation de la valeur

**Files:**
- Create: `sorare_bot/pricing.py`, `sorare_bot/api.py`, `tests/test_pricing.py`, `tests/test_api.py`

**Interfaces:**
- Consumes : `queries.RECENT_PRICES` (Task 1).
- Produces :

```python
# pricing.py
LOOKBACK_DAYS = 30; MIN_SALES = 3; MAX_SALES = 20
FEE_RATE = 0.05   # shortcut: frais vendeur Sorare supposés à 5 %, à vérifier sur sorare.com avant la phase 2
def fair_value(prices_eur_cents: list[int], min_sales: int = MIN_SALES) -> int | None   # statistics.median_low
def is_deal(price: int, fair: int, discount: float) -> bool    # price <= fair * (1 - discount)
def margin(price: int, fair: int) -> int                        # round(fair * (1 - FEE_RATE)) - price

# api.py
API_URL = "https://api.sorare.com/graphql"
_last_call: float = 0.0       # time.monotonic() du dernier appel HTTP
class ApiError(Exception): ...
def graphql(query: str, variables: dict, api_key: str | None = None) -> dict   # renvoie "data"
def recent_prices(player_slug: str, rarity: str, season_year: int, in_season: bool, api_key: str | None = None) -> list[int]
```

`graphql` commence par attendre que 3 s (sans clé) ou 0,3 s (avec clé) se soient écoulées depuis `_last_call` (avec `time.sleep`), puis met `_last_call` à jour. Un seul worker l'appelle, donc pas besoin de verrou. Elle fait ensuite un POST JSON avec `urllib.request`, l'en-tête `APIKEY` si une clé est donnée et un `User-Agent: sorare-bot`. Sur un 429, elle attend `int(Retry-After)` secondes (5 par défaut) et réessaie, au plus 3 fois. Si la réponse contient `errors`, elle lève `ApiError`.

`recent_prices` envoie `season = season_year`, `eligibility = "IN_SEASON" if in_season else "CLASSIC"` et `from = maintenant - LOOKBACK_DAYS`. Filtrer sur la saison évite qu'une carte classic d'une saison bon marché passe pour une bonne affaire face à la médiane d'une saison plus chère. Elle n'envoie pas `first` (l'ordre de tri de `tokenPrices` n'est pas documenté). Elle écarte les `eurCents` nuls, trie par `date` décroissante et garde les `MAX_SALES` premières.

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
  - `test_recent_prices_keeps_latest_20` : `monkeypatch` de `api.graphql`, qui enregistre ses variables. Il renvoie 25 prix datés d'un jour à l'autre (eurCents = 100 × numéro du jour) plus un `eurCents: None`. Avec `recent_prices("p", "limited", 2024, False)`, on attend les 20 plus récents, sans le nul, en ordre décroissant de date. Les variables envoyées doivent contenir `"season": 2024` et `"eligibility": "CLASSIC"`.

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_pricing.py tests/test_api.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter `pricing.py` et `api.py`.**
- [ ] **Step 4 : Relancer les tests.** La même commande doit PASSER.
- [ ] **Step 5 : Vérification en direct.** Prendre dans les fixtures le `player_slug` d'un joueur qui revient souvent (donc très échangé). Avec un petit script jetable, hors du dépôt, appeler `api.graphql` avec une copie de `RECENT_PRICES` qui demande en plus `card { seasonYear }`. Afficher la `date` et le `card.seasonYear` de chaque vente.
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
```

`connect` ouvre la base avec `check_same_thread=False`, parce que `evaluate` écrit les alertes depuis le thread du worker (Task 5).

Tables (clé primaire `offer_id` partout, insertions en `INSERT OR IGNORE`) :
- `listings(offer_id, card_slug, player_slug, rarity, season_year, in_season, price_eur_cents, seen_at)`
- `sales(offer_id, card_slug, player_slug, rarity, season_year, in_season, price_eur_cents, sold_at)`
- `alerts(offer_id, price_eur_cents, fair_eur_cents, sent_at)`

Le temps de vente est `sold_at - seen_at` pour une même `offer_id`. Le jour est `substr(ts, 1, 10)`, en UTC. `hours_covered` est le nombre d'heures distinctes du jour (`substr(ts, 1, 13)`) où au moins une annonce ou une vente a été reçue, toutes raretés confondues. Le rapport montre ainsi les heures où le bot était éteint ou déconnecté, pour ne pas lire un faux creux dans le volume. Les médianes sont calculées en Python avec `statistics.median`. `total_margin_eur_cents` est la somme de `pricing.margin(price, fair)` sur les alertes vendues.

- [ ] **Step 1 : Écrire les tests qui doivent échouer** (`connect(":memory:")`) :
  - `test_save_listing_dedupes` : premier appel `True`, second `False`, `SELECT COUNT(*)` vaut 1. Même test pour `save_sale` et `save_alert`.
  - `test_daily_report_counts_and_time_to_sell` : une annonce limited vue à `2026-12-01T10:00:00+00:00` et vendue (même `offer_id`) à `10:30`, plus une annonce rare jamais vendue, vue à `10:05`. Résultat : `[{"day": "2026-12-01", "rarity": "limited", "listings": 1, "sales": 1, "median_minutes_to_sell": 30.0, "hours_covered": 1}, {"day": "2026-12-01", "rarity": "rare", "listings": 1, "sales": 0, "median_minutes_to_sell": None, "hours_covered": 1}]`.
  - `test_alerts_report_counts_sold` : deux alertes, dont une seule (prix 800, valeur 1000) a sa `offer_id` dans `sales` 12 minutes plus tard. Résultat : `alerts == 2`, `sold == 1`, `median_minutes_to_sell == 12.0`, `total_margin_eur_cents == 150`.

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_store.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter `store.py`.**
- [ ] **Step 4 : Relancer les tests.** `.venv\Scripts\pytest tests/test_store.py -v` doit PASSER.
- [ ] **Step 5 : Commit.** `git commit -m "feat: sqlite store and reports"`.

---

### Task 5 : Alertes, boucle principale et rapport

**Files:**
- Create: `sorare_bot/notify.py`, `sorare_bot/bot.py`, `tests/test_bot.py`
- Modify: `sorare_bot/__main__.py` (ajoute `run` et `report`)

**Interfaces:**
- Consumes : `cable.stream`, `queries.SUBSCRIPTIONS`, `parse.parse_listing/parse_sale`, `api.recent_prices`, `pricing.*`, `store.*`.
- Produces :

```python
# notify.py
def format_alert(listing: Listing, fair: int) -> str
def send(text: str, token: str | None, chat_id: str | None) -> None   # Telegram, sinon print ; n'élève jamais

# bot.py
@dataclass(frozen=True)
class Settings:
    db_path: str = "sorare.db"; api_key: str | None = None
    telegram_token: str | None = None; telegram_chat_id: str | None = None; discount: float = 0.20
def load_dotenv(path: str = ".env") -> None        # lignes KEY=VALUE, ignore # et lignes vides, n'écrase pas l'environnement existant
def load_settings(env: Mapping[str, str]) -> Settings   # variables SORARE_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, DISCOUNT, DB_PATH
def evaluate(listing: Listing, conn, settings: Settings, cache: dict, prices_fn=api.recent_prices, notify_fn=notify.send, now=time.time) -> bool  # True si alerte envoyée
async def run(settings: Settings) -> None
def print_report(conn) -> None
```

Texte exact de l'alerte (prix en euros avec 2 décimales, rareté avec une majuscule) :

```
{player_name} · {Rarity} {season_year}{" · in season" si in_season}
Prix : {price} € · Valeur estimée : {fair} € (-{pct} %)
Marge théorique après frais : {margin} €
https://sorare.com/football/cards/{card_slug}
```

Fonctionnement de `run` : `connect(db_path)`, puis consommation de `stream(SUBSCRIPTIONS, api_key=…)`. Pour `OnListing` : `parse_listing`, puis `save_listing`. Si l'annonce est nouvelle, elle part dans une `asyncio.Queue`. Pour `OnOffer` : `parse_sale`, puis `save_sale`. Un worker unique sort les annonces de la file et appelle `asyncio.to_thread(evaluate, …)` aussitôt, sans attente de son côté : l'espacement des appels est fait dans `api.graphql` et ne concerne que les vrais appels. Toute exception dans `evaluate` est loguée avec le slug de la carte, et le worker continue. `evaluate` met les prix en cache par `(player_slug, rarity, season_year, in_season)` pendant 6 h. Elle n'alerte que si `fair_value` n'est pas `None`, que `is_deal` est vrai et que `save_alert` renvoie `True` (pas d'alerte en double). `print_report` affiche `daily_report` sous forme de tableau texte, avec la colonne « heures couvertes », puis le résumé `alerts_report` en euros.

- [ ] **Step 1 : Écrire les tests qui doivent échouer** (`connect(":memory:")`, faux `prices_fn` / `notify_fn` qui enregistrent leurs appels) :
  - `test_evaluate_alerts_once` : annonce à 700 cents, `prices_fn` renvoie `[1000] * 5`. Le premier `evaluate` renvoie `True`, et `notify_fn` est appelée une fois avec un texte qui contient `https://sorare.com/football/cards/<slug>`. Le second `evaluate` sur la même annonce renvoie `False`, et `notify_fn` n'est toujours appelée qu'une fois.
  - `test_evaluate_in_worker_thread` : la connexion est ouverte dans le thread principal, puis `asyncio.run(asyncio.to_thread(evaluate, listing, conn, …))` doit renvoyer `True`, sans `sqlite3.ProgrammingError`.
  - `test_evaluate_no_alert_when_few_sales` : `prices_fn` renvoie `[1000, 1000]`. Résultat : `False`, aucun appel à `notify_fn`, table `alerts` vide.
  - `test_evaluate_uses_cache` : deux annonces avec le même joueur, la même rareté, la même saison et la même éligibilité donnent un seul appel à `prices_fn`. Une annonce du même joueur dans une autre saison donne un deuxième appel. Avec `now` avancé de 6 h + 1 s, la première combinaison provoque un nouvel appel.
  - `test_format_alert` : une `Listing` fixée (Jean Test, limited, 2025, in season, 700 cents), avec une valeur de 1000, donne exactement le texte attendu, en 4 lignes.
  - `test_send_without_token_prints` (`capsys`), et `test_send_swallows_network_error` : `urlopen` lève `URLError`, aucune exception ne doit sortir.
  - `test_load_settings` : `{}` donne les valeurs par défaut. `{"DISCOUNT": "0.3", "SORARE_API_KEY": "k"}` donne `discount == 0.3` et `api_key == "k"`.

- [ ] **Step 2 : Lancer les tests.** `.venv\Scripts\pytest tests/test_bot.py -v` doit ÉCHOUER.
- [ ] **Step 3 : Implémenter `notify.py` et `bot.py`, puis brancher `run` et `report` dans `__main__.py`** (`load_dotenv()` puis `load_settings(os.environ)`).
- [ ] **Step 4 : Lancer toute la suite.** `.venv\Scripts\pytest -v` doit PASSER entièrement.
- [ ] **Step 5 : Test de fumée en direct.** Créer `.env` avec le token Telegram et le chat id de Noah, et sa clé API s'il l'a créée (Noah les colle lui-même ; ne jamais les afficher).
  - Lancer `$env:DISCOUNT="-0.5"; .venv\Scripts\python -m sorare_bot run` pendant environ 2 minutes. Avec cette remise négative, presque toutes les annonces déclenchent une alerte. Il faut recevoir au moins une alerte Telegram avec un lien qui fonctionne.
  - Arrêter (Ctrl+C). Lancer `Remove-Item Env:DISCOUNT` (sinon la remise de -0,5 reste active dans la session PowerShell), et supprimer `sorare.db`.
  - Relancer `.venv\Scripts\python -m sorare_bot run` pendant 15 minutes. `.venv\Scripts\python -m sorare_bot report` doit alors montrer au moins une ligne avec `listings > 0`.
- [ ] **Step 6 : Commit.** `git commit -m "feat: deal alerts, run loop and report"`.

---

## Après le plan (hors code)

- Créer la clé API sur `sorare.com/settings/developer` si ce n'est pas fait : sans elle, le bot ne peut évaluer que 20 nouveaux joueurs par minute.
- Laisser `python -m sorare_bot run` tourner environ 7 jours. Le PC doit rester allumé et ne pas se mettre en veille. Après un réveil, le bot se reconnecte tout seul, et la colonne « heures couvertes » montre les trous.
- Ensuite, `python -m sorare_bot report` donne le volume réel par jour et par rareté, le temps de vente des annonces, et ce qu'auraient rapporté les alertes. C'est sur ces chiffres que se décide la phase 2 (achat et revente automatiques).

## Hors périmètre (volontairement)

L'achat et la vente automatiques, ainsi que toute signature de transaction (Base/Solana). Les enchères (`tokenAuctionWasUpdated`). Les autres sports et raretés. Un modèle de prix tenant compte des blessures, de la forme, du club, du niveau de la carte ou de son numéro de série. Un tableau de bord graphique. Le lancement automatique au démarrage de Windows.
