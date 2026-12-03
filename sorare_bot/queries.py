"""Chaînes GraphQL utilisées par le bot Sorare."""

ON_LISTING = """subscription OnListing {
  anyCardWasUpdated(events: [offer_event_opened], rarities: [limited, rare], sports: [FOOTBALL]) {
    eventType
    card {
      slug rarityTyped seasonYear inSeasonEligible
      anyPlayer { slug displayName }
      liveSingleSaleOffer { id receiverSide { amounts { eurCents usdCents gbpCents wei lamport referenceCurrency } } senderSide { anyCards { slug } } }
    }
  }
}"""

ON_OFFER = """subscription OnOffer {
  tokenOfferWasUpdated(sports: [FOOTBALL]) {
    id status type
    senderSide { amounts { eurCents } anyCards { slug rarityTyped seasonYear inSeasonEligible anyPlayer { slug } } }
    receiverSide { amounts { eurCents usdCents gbpCents wei lamport referenceCurrency } anyCards { slug } }
  }
}"""

RECENT_PRICES = """query RecentPrices($playerSlug: String!, $rarity: Rarity!, $season: Int, $eligibility: SeasonEligibility, $from: ISO8601DateTime) {
  tokens { tokenPrices(playerSlug: $playerSlug, rarity: $rarity, season: $season, seasonEligibility: $eligibility, from: $from) { date amounts { eurCents usdCents gbpCents wei lamport referenceCurrency } deal { __typename ... on TokenOffer { id type } } } }
}"""

FLOOR_LISTINGS = """query FloorListings($playerSlug: String!, $rarity: String!, $season: String!) {
  searchCards(onSaleOnly: true, page: 1, pageSize: 3, sorts: [{field: "price", direction: ASC}], filters: [
    {field: "player.slug", operator: EQUAL, values: [{stringValue: $playerSlug}]},
    {field: "rarity", operator: EQUAL, values: [{stringValue: $rarity}]},
    {field: "season", operator: EQUAL, values: [{stringValue: $season}]},
    {field: "sale.type", operator: EQUAL, values: [{stringValue: "SingleSaleOffer"}]}
  ]) {
    hits { slug card { liveSingleSaleOffer { id receiverSide { amounts { eurCents usdCents gbpCents wei lamport referenceCurrency } } } } }
  }
}"""

EXCHANGE_RATE = """query ExchangeRate { config { exchangeRate { ethRates { eurCents usdCents gbpCents lamport } } } }"""

SUBSCRIPTIONS: dict[str, str] = {
    "OnListing": ON_LISTING,
    "OnOffer": ON_OFFER,
}
