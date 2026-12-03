# Sorare Bot — Observateur de marché et alertes

Bot d'observation en temps réel du marché **football** Sorare pour les raretés **Limited** et **Rare**. Il enregistre toutes les mises en vente et ventes acceptées dans une base SQLite locale, estime la valeur de revente de chaque carte et affiche les opportunités sur une page web locale accompagnée de notifications Windows. Il fonctionne strictement en **lecture seule** : aucun achat automatique, aucune mutation GraphQL, aucun mot de passe Sorare et aucune clé de wallet ne sont utilisés.

## Comment il repère une affaire

Une annonce n'est retenue que si la carte peut être revendue avec une marge nette suffisante après frais de marché :

1. **Médiane des reventes entre joueurs uniquement** : le bot interroge l'historique `tokenPrices` sur les **30 derniers jours** pour le même joueur, la même rareté, la même saison et la même éligibilité (*in-season* ou *classic*). Seules les reventes entre joueurs (`TokenOffer` de type `SINGLE_SALE_OFFER`) sont conservées ; les ventes primaires de cartes neuves par Sorare (`TokenPrimaryOffer`, `TokenAuction`), souvent 3 à 6 fois plus chères, sont exclues. La valeur de référence est la médiane basse des 20 dernières reventes.
2. **Liquidité minimale** : il faut au moins **3 reventes** sur les 30 derniers jours (`MIN_SALES = 3`). En dessous, le bot n'estime pas la carte et n'émet pas d'alerte. Il l'écarte aussi si sa **dernière revente est sous la médiane** : le prix est en train de baisser.
3. **Plancher en direct des autres annonces** : si le prix demandé passe le premier filtre face à la médiane, le bot interroge `searchCards` pour lire l'annonce `SingleSaleOffer` concurrente la moins chère déjà en ligne (en excluant l'annonce évaluée). On ne revend pas plus cher que la concurrence. **Sans aucune annonce concurrente, pas d'alerte** : rien ne confirme le prix.
4. **Revente estimée et marge nette** : la revente estimée vaut `min(médiane des reventes, plancher des autres annonces)`. Sorare prélevant **5 %** de frais de marché (`FEE_RATE = 0.05`), la marge nette vaut `round(revente_estimée × 0,95) - prix`.
5. **Double seuil d'alerte** : la marge nette doit être à la fois supérieure ou égale à `MIN_MARGIN_EUR` (**1,00 €** par défaut) **et** à `MIN_MARGIN_PCT` du prix d'achat (**15 %** par défaut).

**Exemple chiffré :**

- Une carte est mise en vente à **6,00 €**.
- La médiane de ses 12 dernières reventes entre joueurs est de **10,00 €**, et la moins chère des autres annonces en ligne est à **8,00 €**.
- Revente estimée : `min(10,00 €, 8,00 €) = 8,00 €`.
- Net vendeur après 5 % de frais : `8,00 € × 0,95 = 7,60 €`, soit une marge nette de `7,60 € - 6,00 € = 1,60 €`.
- Les deux seuils sont respectés (`1,60 € >= 1,00 €` et `1,60 € / 6,00 € = 26,7 % >= 15 %`) : **une alerte est déclenchée**. Si un concurrent proposait déjà la carte à **6,50 €**, la revente estimée tomberait à 6,50 € (6,18 € net, soit +0,18 € de marge) et aucune alerte ne serait émise.

## Fonctionnement

```mermaid
flowchart LR
    WS["Websocket Sorare<br/>OnListing / OnOffer"] --> Parse["Parse + conversion EUR"]
    Parse --> DB[("Base SQLite<br/>listings et sales")]
    Parse --> Queue["File d'évaluation<br/>plus récentes d'abord, > 2 min jetées"]
    Queue --> GQL["API GraphQL Sorare<br/>tokenPrices, searchCards, taux ETH"]
    GQL --> Alerts[("Alertes SQLite<br/>marge nette >= seuils")]
    Alerts --> Web["Page locale 127.0.0.1:8765<br/>+ notifications Windows"]
```

## Installation (Windows / PowerShell)

Prérequis : **Python 3.12+** (l'environnement utilise uniquement `websockets>=14` à l'exécution, et `pytest` pour les tests).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -e .[dev]
Copy-Item .env.example .env
```

Éditez ensuite `.env` selon vos besoins :

| Variable | Rôle | Défaut |
| --- | --- | --- |
| `SORARE_API_KEY` | Clé API Sorare gratuite (`sorare.com/settings/developer`). **Recommandée** : passe la limite de 20 à 200 appels/min. | *(vide)* |
| `MIN_MARGIN_EUR` | Marge nette minimale en euros après frais de 5 % pour déclencher une alerte. | `1.00` |
| `MIN_MARGIN_PCT` | Marge nette minimale rapportée au prix d'achat (`0.15` = 15 %). | `0.15` |
| `DB_PATH` | Chemin vers la base de données SQLite locale. | `sorare.db` |

> **Sécurité :** ne commitez jamais votre fichier `.env` (il est déjà ignoré par `.gitignore`, tout comme `*.db` et `*.db-*`).

## Utilisation

- **Lancer l'observateur et la page d'alertes :**

  ```powershell
  .venv\Scripts\python -m sorare_bot run
  ```

  Le bot ouvre automatiquement `http://localhost:8765` (servi uniquement sur `127.0.0.1:8765`). Cliquez une fois sur **« Activer les notifications »** pour autoriser les notifications Windows. Désactivez la mise en veille de Windows : PC endormi, le bot n'enregistre rien et ne signale rien. En cas de coupure réseau ou de réveil, le client websocket se reconnecte automatiquement et la colonne **heures couvertes** du rapport signale les éventuels trous.

- **Afficher le rapport dans le terminal :**

  ```powershell
  .venv\Scripts\python -m sorare_bot report
  ```

  Affiche les volumes quotidiens par rareté (`Limited` / `Rare`), le temps de vente médian, le nombre d'heures couvertes par jour et le bilan des alertes (voir plus bas).

- **Capturer des trames brutes (développement) :**

  ```powershell
  .venv\Scripts\python -m sorare_bot capture 30
  ```

  Enregistre les `N` premières trames `data` de chaque abonnement (`OnListing`, `OnOffer`) dans `tests/fixtures/`. *(Contrairement à `run` et `report`, `capture` ne charge pas `.env` et lit directement `SORARE_API_KEY` dans l'environnement si elle est définie.)*

## Ce que montre la page locale

- **En-tête** : état de la connexion websocket (`connecté` / `déconnecté`), volumes d'annonces et de ventes du jour, bouton d'activation des notifications Windows et compteur discret des annonces non évaluées lorsque l'attente dépasse 2 minutes.
- **Alertes en direct** (rafraîchies toutes les 5 s) : nom du joueur, rareté, saison (*in-season* le cas échéant), prix demandé, revente estimée, prix plancher concurrent (*« Moins chère ailleurs »*), médiane des reventes, marge nette estimée, ventes réelles survenues depuis l'alerte, lien direct vers la carte sur Sorare et badge *« achetée par un autre en X min »*. Un clic sur une notification Windows ouvre directement la carte.
- **Rapport** (rafraîchi toutes les 30 s) : tableau quotidien par rareté (annonces, ventes, temps de vente médian, heures couvertes) et bilan des alertes.

### Lire le bilan des alertes

Le bilan répond à une question : *si j'avais acheté chaque carte signalée, qu'est-ce que le marché m'en aurait donné ensuite ?* Pour chaque alerte, le bot relit dans l'historique Sorare (au lancement, puis toutes les 6 h) les reventes entre joueurs du même joueur, de la même rareté et de la même saison dans les **7 jours** qui suivent. Les ventes faites pendant que le PC était éteint sont donc comptées.

- **suivies d'une vraie vente** : alertes pour lesquelles au moins une carte comparable s'est vendue ensuite ;
- **gagnantes** : celles où la médiane de ces ventes, moins 5 % de frais, dépasse le prix d'achat ;
- **résultat net aux prix réels** : total des gains et des pertes sur les alertes suivies ;
- **argent bloqué, sans vente depuis** : prix d'achat cumulé des alertes sans aucune vente comparable.

Le bilan reste une simulation : il suppose que ta carte se vend au prix des suivantes.

## Limites connues

- **Capacité sans clé API** : le flux reçoit environ 180 annonces par minute alors que l'API sans clé est plafonnée à 20 recherches de prix par minute (1 appel toutes les 3 s, contre 0,3 s avec une clé). La file traite les plus récentes d'abord et jette celles qui attendent plus de 2 minutes.
- **Taux de change du jour** : les prix fixés en ETH (`WEI`), USD, GBP ou SOL (`LAMPORT`) sont convertis en centimes d'euro avec le taux ETH actuel (rafraîchi toutes les heures), y compris pour les ventes passées des 30 derniers jours.
- **Détails de carte ignorés** : le niveau / XP, le numéro de série, les éditions spéciales, la forme ou les blessures ne sont pas pris en compte dans l'estimation.
- **Achat manuel uniquement** : le bot ne passe aucun ordre et ne suit pas les enchères (`tokenAuctionWasUpdated`) ni les autres sports/raretés. Note : au passage à la règle de marge nette (migration `user_version = 1`), les anciennes alertes de la base sont réinitialisées tout en conservant `listings` et `sales`.

## Structure du projet et tests

```text
pyproject.toml            Dépendances (websockets>=14, pytest) et configuration pytest
.gitignore                Ignore .env, *.db, *.db-*, .venv/ et __pycache__/
.env.example              Modèle documenté des variables d'environnement
README.md                 Documentation du projet
sorare_bot/__init__.py    Package sorare_bot
sorare_bot/__main__.py    CLI : run, report et capture
sorare_bot/queries.py     Abonnements et requêtes GraphQL Sorare
sorare_bot/cable.py       Client ActionCable websocket avec reconnexion et watchdog
sorare_bot/parse.py       Parsing des annonces/ventes et conversion en centimes d'euro
sorare_bot/pricing.py     Médiane des reventes, frais de 5 % et règle de marge nette
sorare_bot/api.py         Appels HTTP GraphQL (espacement, 429, prix, plancher, taux ETH)
sorare_bot/store.py       Base SQLite (WAL, migration, déduplication, rapports et bilan des alertes)
sorare_bot/web.py         Serveur HTTP local 127.0.0.1:8765 (page HTML + API JSON)
sorare_bot/page.html      Interface web autonome et notifications navigateur
sorare_bot/bot.py         Configuration, file FreshQueue, cache 6 h, évaluation et boucle run
tests/                    Tests unitaires (test_*.py) et fixtures réelles (tests/fixtures/)
```

Lancer la suite de tests (sans appel réseau) :

```powershell
.venv\Scripts\pytest
```

## Avertissement

Projet indépendant non affilié à Sorare. Il respecte les limites de débit de l'API publique Sorare et sert uniquement à l'observation et à l'aide à la décision manuelle. Utilisation à vos propres risques.
