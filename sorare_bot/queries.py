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
  tokens { tokenPrices(playerSlug: $playerSlug, rarity: $rarity, season: $season, seasonEligibility: $eligibility, from: $from) { date amounts { eurCents usdCents gbpCents wei lamport referenceCurrency } } }
}"""

EXCHANGE_RATE = """query ExchangeRate { config { exchangeRate { ethRates { eurCents usdCents gbpCents lamport } } } }"""

SUBSCRIPTIONS: dict[str, str] = {
    "OnListing": ON_LISTING,
    "OnOffer": ON_OFFER,
}
