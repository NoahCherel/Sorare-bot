# Faits observés sur les payloads réels (capture du 2026-12-01)

Capture réalisée via `.venv\Scripts\python -m sorare_bot capture 60` sur `wss://ws.sorare.com/cable` (60 trames `OnListing_*.json` et 60 trames `OnOffer_*.json`, après ajout des devises `usdCents`, `gbpCents`, `wei`, `lamport` et `referenceCurrency` dans `sorare_bot/queries.py`).

## Réponses aux points (a) à (f)

- **(a) Valeur exacte de `status` pour une offre acceptée :** `"accepted"` (observé dans [`OnOffer_49.json`](OnOffer_49.json) pour une `SINGLE_SALE_OFFER`, ainsi que dans [`OnOffer_39.json`](OnOffer_39.json) pour une `DIRECT_OFFER`). Autres statuts observés dans le flux : `"opened"` ([`OnOffer_3.json`](OnOffer_3.json)), `"cancelled"` ([`OnOffer_8.json`](OnOffer_8.json)), `"ready_for_scoring"` ([`OnOffer_6.json`](OnOffer_6.json)), `"settlable"` ([`OnOffer_10.json`](OnOffer_10.json)) et `"pending_migration"` ([`OnOffer_13.json`](OnOffer_13.json)).
- **(b) Côté carte / côté prix pour `SINGLE_SALE_OFFER` :** `senderSide.anyCards` porte la carte (1 carte, avec `senderSide.amounts.eurCents` à `0`) et `receiverSide.amounts` porte le prix (`receiverSide.anyCards` est `[]`). Observé dans [`OnOffer_49.json`](OnOffer_49.json) et [`OnListing_4.json`](OnListing_4.json) / [`OnOffer_3.json`](OnOffer_3.json).
- **(c) `eurCents` quand le prix est fixé en ETH :** **Non**, `eurCents` vaut `null` sur les annonces et offres ouvertes/annulées lorsque le vendeur fixe son prix hors EUR (en ETH/`WEI`, `USD` ou `GBP`). Observé dans [`OnListing_32.json`](OnListing_32.json) (`WEI`: `"10400000000000000"`), [`OnListing_11.json`](OnListing_11.json) (`USD`: `55`) et [`OnListing_19.json`](OnListing_19.json) (`GBP`: `150`).
- **(d) Correspondance `liveSingleSaleOffer.id` (`OnListing`) ↔ `id` (`OnOffer`) :** **Oui**, les deux désignent exactement la même offre avec le même identifiant `SingleSaleOffer:<uuid>`. Paires identiques observées directement pendant la capture :
  - [`OnListing_4.json`](OnListing_4.json) ↔ [`OnOffer_3.json`](OnOffer_3.json) (`SingleSaleOffer:0a676084-864a-413f-a2ff-d04f3a65049b`, `EUR`)
  - [`OnListing_11.json`](OnListing_11.json) ↔ [`OnOffer_21.json`](OnOffer_21.json) (`SingleSaleOffer:4d927065-3632-4a71-a7aa-38d256ba4e03`, `USD`)
  - [`OnListing_19.json`](OnListing_19.json) ↔ [`OnOffer_22.json`](OnOffer_22.json) (`SingleSaleOffer:184ff8da-39a8-4046-9cb2-65cdd09aaefe`, `GBP`)
  - [`OnListing_32.json`](OnListing_32.json) ↔ [`OnOffer_41.json`](OnOffer_41.json) (`SingleSaleOffer:37243fcf-4706-49da-8189-7951bb65e2ab`, `WEI`)
- **(e) URL de carte `https://sorare.com/football/cards/{slug}` :** **Oui**, l'URL ouvre bien la carte correspondante (HTTP 200 vérifié sur `lucas-michal-2025-limited-447` issu de [`OnListing_4.json`](OnListing_4.json), confirmant la vérification de Task 1).
- **(f) Champs de `amounts` remplis par `referenceCurrency` :**
  - Dans `OnListing` (58 annonces avec offre sur 60 trames : **43 `EUR`**, **10 `USD`**, **2 `GBP`**, **3 `WEI`**, plus 1 trame nulle et 1 offre nulle) : seul le champ correspondant à `referenceCurrency` est rempli, tous les autres champs de devise valent `null`. Aucune annonce hors euro n'a le champ de sa propre devise à `null` :
    - `EUR` (43 annonces) : `eurCents` (entier) + `referenceCurrency` ; ex. [`OnListing_4.json`](OnListing_4.json)
    - `USD` (10 annonces) : `usdCents` (entier) + `referenceCurrency` ; ex. [`OnListing_11.json`](OnListing_11.json)
    - `GBP` (2 annonces) : `gbpCents` (entier) + `referenceCurrency` ; ex. [`OnListing_19.json`](OnListing_19.json)
    - `WEI` (3 annonces) : `wei` (chaîne) + `referenceCurrency` ; ex. [`OnListing_32.json`](OnListing_32.json)
    - `LAMPORT` : non observé dans cette capture.
  - Dans `OnOffer` (59 offres non nulles : 45 `EUR`, 7 `USD`, 5 `WEI`, 2 `GBP`) :
    - Sur les offres `"opened"` et `"cancelled"`, seul le champ de `referenceCurrency` est rempli (comme dans `OnListing`, ex. [`OnOffer_8.json`](OnOffer_8.json), [`OnOffer_21.json`](OnOffer_21.json), [`OnOffer_22.json`](OnOffer_22.json), [`OnOffer_41.json`](OnOffer_41.json)).
    - Sur les offres `"accepted"`, `"ready_for_scoring"`, `"settlable"` et `"pending_migration"` (10 offres `EUR` dont [`OnOffer_49.json`](OnOffer_49.json), [`OnOffer_6.json`](OnOffer_6.json), [`OnOffer_10.json`](OnOffer_10.json), [`OnOffer_13.json`](OnOffer_13.json), ainsi que [`OnOffer_39.json`](OnOffer_39.json) `DIRECT_OFFER` en `WEI` à `0`), les 5 champs (`eurCents`, `usdCents`, `gbpCents`, `wei`, `lamport`) sont tous remplis.

## Autres observations utiles pour la suite

- La toute première trame `data` de chaque abonnement peut être nulle : `{"anyCardWasUpdated": null}` ([`OnListing_1.json`](OnListing_1.json)) et `{"tokenOfferWasUpdated": null}` ([`OnOffer_1.json`](OnOffer_1.json)).
- Certaines trames `OnListing` (`offer_event_opened`) arrivent avec `liveSingleSaleOffer: null` (ex. [`OnListing_31.json`](OnListing_31.json)).
- `tokenOfferWasUpdated` (`OnOffer`) se déclenche aussi sur le statut `"opened"` (ex. [`OnOffer_3.json`](OnOffer_3.json)) et sur les offres `DIRECT_OFFER` acceptées avec plusieurs cartes (ex. [`OnOffer_39.json`](OnOffer_39.json)).
