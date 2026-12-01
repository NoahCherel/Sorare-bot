# Faits observés sur les payloads réels (capture du 2026-12-01)

Capture réalisée via `.venv\Scripts\python -m sorare_bot capture 30` sur `wss://ws.sorare.com/cable` (30 trames `OnListing_*.json` et 30 trames `OnOffer_*.json`, sans modification de `queries.py`).

## Réponses aux points (a) à (e)

- **(a) Valeur exacte de `status` pour une offre acceptée :** `"accepted"` (observé dans [`OnOffer_7.json`](OnOffer_7.json), [`OnOffer_8.json`](OnOffer_8.json), [`OnOffer_9.json`](OnOffer_9.json), [`OnOffer_10.json`](OnOffer_10.json), [`OnOffer_12.json`](OnOffer_12.json) et [`OnOffer_14.json`](OnOffer_14.json)). Autres statuts observés dans le flux : `"opened"`, `"cancelled"`, `"pending_migration"`, `"ready_for_scoring"`, `"settlable"`.
- **(b) Côté carte / côté prix pour `SINGLE_SALE_OFFER` :** `senderSide.anyCards` porte la carte (1 carte, avec `senderSide.amounts.eurCents` à `0`) et `receiverSide.amounts.eurCents` porte le prix (`receiverSide.anyCards` est `[]`). Observé dans [`OnOffer_7.json`](OnOffer_7.json) et [`OnListing_15.json`](OnListing_15.json) / [`OnOffer_22.json`](OnOffer_22.json).
- **(c) `eurCents` quand le prix est fixé en ETH :** **Non**, `eurCents` vaut `null` lorsque le vendeur fixe son prix hors EUR (y compris en ETH/WEI, ainsi qu'en USD ou GBP). Observé dans [`OnListing_24.json`](OnListing_24.json) (`daizen-maeda-2026-rare-51`, `eurCents: null`, vérifié via `anyCards` comme étant en `referenceCurrency: "WEI"` à `1100000000000000` wei), ainsi que [`OnListing_19.json`](OnListing_19.json) / [`OnOffer_25.json`](OnOffer_25.json) (USD) et [`OnListing_28.json`](OnListing_28.json) (GBP).
- **(d) Correspondance `liveSingleSaleOffer.id` (`OnListing`) ↔ `id` (`OnOffer`) :** **Oui**, les deux désignent exactement la même offre avec le même identifiant `SingleSaleOffer:<uuid>`. Paires identiques observées directement pendant la capture :
  - [`OnListing_14.json`](OnListing_14.json) ↔ [`OnOffer_29.json`](OnOffer_29.json) (`SingleSaleOffer:05c2b83d-05a6-48d7-bf40-7454f37e8a22`)
  - [`OnListing_15.json`](OnListing_15.json) ↔ [`OnOffer_22.json`](OnOffer_22.json) (`SingleSaleOffer:68c0756c-b3f5-4923-b078-58d21be68480`)
  - [`OnListing_16.json`](OnListing_16.json) ↔ [`OnOffer_24.json`](OnOffer_24.json) (`SingleSaleOffer:fcd72ba8-e4ae-4f1f-aaeb-b6a3823c31a9`)
  - [`OnListing_17.json`](OnListing_17.json) ↔ [`OnOffer_23.json`](OnOffer_23.json) (`SingleSaleOffer:41f9ecab-e071-4eef-a806-7805611fcb00`)
  - [`OnListing_19.json`](OnListing_19.json) ↔ [`OnOffer_25.json`](OnOffer_25.json) (`SingleSaleOffer:b80c498e-94f5-4865-9144-ae8096e9f41f`)
- **(e) URL de carte `https://sorare.com/football/cards/{slug}` :** **Oui**, l'URL ouvre bien la carte correspondante. Vérifié sur `ruben-santos-gato-alves-dias-2025-limited-997` (issu de [`OnListing_15.json`](OnListing_15.json)) : HTTP 200 avec `<title>Rúben Dias 2025-26 • Limited 997/1000 • Sorare Football</title>` et `og:url` correspondant (alors qu'un slug inexistant renvoie HTTP 404).

## Autres observations utiles pour la suite

- La toute première trame `data` de chaque abonnement peut être nulle : `{"anyCardWasUpdated": null}` ([`OnListing_1.json`](OnListing_1.json)) et `{"tokenOfferWasUpdated": null}` ([`OnOffer_1.json`](OnOffer_1.json)).
- Plusieurs événements `OnListing` (`offer_event_opened`) arrivent avec `liveSingleSaleOffer: null` (ex. [`OnListing_2.json`](OnListing_2.json), [`OnListing_3.json`](OnListing_3.json)).
- `tokenOfferWasUpdated` (`OnOffer`) se déclenche aussi sur le statut `"opened"` (ex. [`OnOffer_22.json`](OnOffer_22.json)), en plus de `"accepted"`, `"cancelled"`, etc.
