// Topic concepts a reader may type in plain words (K-951, decision 0851). `ask` holds true synonyms
// only: a narrower word ("deepfake", "solar") is never widened to its concept, and is searched as
// typed. `terms` are what Kestrel searches in bills (titles, short descriptions, subjects) and in
// code section headings; each is precise in a bill title, and none has a common word as its
// English stem ("governance" stems to "govern" and matches every "government").
export type Concept = {
  /** Stable key, used in addresses ("ai"). */
  key: string;
  /** Plain label shown to the reader ("artificial intelligence"). */
  label: string;
  /** Lower-case words and phrases a reader may type. */
  ask: string[];
  /** What Kestrel searches. */
  terms: string[];
  /** Terms for code headings when they should differ from `terms`. */
  headings?: string[];
  /**
   * Bill terms beside another topic, when `terms` must be narrower alone: "zoning" has the stem of
   * "zone" and "parking" of "park", so alone each is searched by its phrases.
   */
  combined?: string[];
  /** Keys of concepts that contain this one, offered when a topic matches little. */
  wider?: string[];
  /** Often city or county law. */
  local?: true;
};

/** Synonyms and terms are written "a|b|c", to keep one concept to a line or two. */
const concept = (key: string, label: string, ask: string, terms: string, more: Pick<Concept, "local" | "headings" | "combined" | "wider"> = {}): Concept => ({
  key,
  label,
  ask: ask.split("|"),
  terms: terms.split("|"),
  ...more,
});
const LOCAL = { local: true } as const;

export const CONCEPTS: readonly Concept[] = [
  concept(
    "abortion",
    "abortion",
    "abortion|abortions|reproductive health|reproductive rights|pro-life|pro-choice",
    "abortion|reproductive health|termination of pregnancy|unborn child",
  ),
  concept(
    "ai",
    "artificial intelligence",
    "ai|a.i.|artificial intelligence",
    "artificial intelligence|automated decision|deepfake|chatbot|machine learning|algorithmic",
    {
      headings: [
        "artificial intelligence",
        "automated decision",
        "deepfake",
        "synthetic media",
        "digital replica",
        "chatbot",
        "machine learning",
        "algorithmic",
      ],
    },
  ),
  concept("energy", "energy", "energy", "energy|electric utility|electric power|solar|natural gas|nuclear"),
  concept(
    "governance",
    "government ethics and transparency",
    "governance|government transparency|government ethics|good government|open government",
    "open meetings|public records|government ethics|ethics commission|government transparency|government accountability",
  ),
  concept(
    "immigration",
    "immigration",
    "immigration|immigrant|immigrants|migrants|undocumented immigrants",
    "immigration|immigrant|refugee|asylum|noncitizen",
  ),
  concept(
    "guns",
    "guns",
    "gun|guns|gun control|gun rights|firearm|firearms|second amendment",
    "firearm|gun|assault weapon|concealed carry|ammunition",
  ),
  concept(
    "affordable-housing",
    "affordable housing",
    "affordable housing|housing affordability|low-income housing",
    "affordable housing|housing affordability|workforce housing|low-income housing",
  ),
  concept(
    "school-vouchers",
    "school vouchers",
    "school voucher|vouchers|school choice|education savings account",
    "school choice|education savings account|school voucher|scholarship account|private school tuition",
    { wider: ["school-funding"] },
  ),
  concept(
    "voting-rights",
    "voting rights",
    "voting rights|voting access",
    "voting rights|voter registration|absentee ballot|early voting|voter identification|vote by mail",
    { wider: ["elections"] },
  ),
  concept(
    "voter-id",
    "voter identification",
    "voter id|voter identification",
    "voter identification|voter id|photo identification",
    { wider: ["elections"] },
  ),
  concept(
    "vote-by-mail",
    "voting by mail",
    "vote by mail|voting by mail|mail-in voting|mail-in ballot|absentee voting|absentee ballot",
    "vote by mail|voting by mail|absentee ballot|absentee voting|mail-in ballot|mail ballot",
    { wider: ["elections"] },
  ),
  concept("elections", "elections", "election|elections", "election|ballot|voter"),
  concept(
    "ice-cream",
    "ice cream",
    "ice cream|frozen dessert",
    "ice cream|frozen dessert",
    { wider: ["food-service", "dairy"] },
  ),
  concept(
    "food-trucks",
    "food trucks",
    "food truck|food cart|mobile food|food vendor",
    "food truck|mobile food|food vendor|food cart",
    { local: true, wider: ["food-service"] },
  ),
  concept(
    "short-term-rentals",
    "short-term rentals",
    "short-term rental|vacation rental|airbnb|vrbo",
    "short-term rental|vacation rental|transient lodging",
    LOCAL,
  ),
  concept(
    "right-to-repair",
    "right to repair",
    "right to repair|fair repair",
    "right to repair|fair repair",
    { wider: ["consumer-protection"] },
  ),
  concept("pfas", "PFAS", "pfas|pfoa|pfos|forever chemicals", "pfas|perfluoroalkyl|forever chemicals"),
  concept(
    "psychedelics",
    "psychedelics",
    "psychedelic|psilocybin|magic mushrooms",
    "psilocybin|psychedelic|ibogaine",
    { wider: ["controlled-substances"] },
  ),
  concept("kratom", "kratom", "kratom", "kratom", { wider: ["controlled-substances"] }),
  concept(
    "daylight-saving",
    "daylight saving time",
    "daylight saving time|daylight savings time|daylight savings|daylight saving",
    "daylight saving time|daylight savings time",
  ),
  concept("data-centers", "data centers", "data center|data centre", "data center"),
  concept(
    "noncompetes",
    "noncompete agreements",
    "noncompete|non-compete|noncompete agreement|non-compete agreement|non-compete clause",
    "noncompete|covenant not to compete|noncompetition agreement",
  ),
  concept(
    "library-books",
    "school library books",
    "school library books|school library|book ban|banned books|library books",
    "school library|library materials",
  ),
  concept(
    "zoning",
    "zoning",
    "zoning|land use",
    "zoning ordinance|zoning regulation|zoning law|planning and zoning|land use regulation|land use planning",
    { local: true, combined: ["zoning", "land use"], headings: ["zoning", "land use"] },
  ),
  concept("cannabis", "cannabis", "cannabis|marijuana", "cannabis|marijuana"),
  concept("hemp", "hemp", "hemp|cbd", "hemp|cannabidiol"),
  concept(
    "vaping",
    "vaping",
    "vaping|vape|e-cigarette",
    "vaping|vapor product|e-cigarette|electronic cigarette|electronic smoking",
  ),
  concept("tobacco", "tobacco", "tobacco|cigarettes|smoking", "tobacco|cigarette|nicotine"),
  concept(
    "alcohol",
    "alcohol",
    "alcohol|liquor|alcoholic beverage",
    "alcoholic beverage|liquor|alcohol|brewery|winery|distilled spirits",
  ),
  concept("gambling", "gambling", "gambling", "gambling|wagering|casino|lottery|fantasy sports|sports betting"),
  concept(
    "sports-betting",
    "sports betting",
    "sports betting|sports gambling|sports wagering",
    "sports betting|sports wagering|sports wager|sports pool",
    { wider: ["gambling"] },
  ),
  concept("minimum-wage", "minimum wage", "minimum wage|living wage", "minimum wage|living wage|tipped wage"),
  concept(
    "paid-leave",
    "paid leave",
    "paid leave|paid family leave|family leave",
    "paid family leave|paid sick leave|family medical leave|paid leave|parental leave",
  ),
  concept("credit-unions", "credit unions", "credit union", "credit union"),
  concept("civil-unions", "civil unions", "civil union", "civil union"),
  concept(
    "unions",
    "labor unions",
    "union|labor union|collective bargaining",
    "labor union|collective bargaining|union dues|labor organization|right to work",
  ),
  concept(
    "workers-compensation",
    "workers' compensation",
    "workers compensation|workers' compensation|workers comp|workers' comp",
    "workers compensation|workers' compensation|industrial insurance",
  ),
  concept(
    "unemployment",
    "unemployment insurance",
    "unemployment|unemployment benefits|unemployment insurance",
    "unemployment insurance|unemployment benefit|unemployment compensation",
  ),
  concept("property-tax", "property tax", "property tax|property taxes", "property tax|ad valorem tax"),
  concept("income-tax", "income tax", "income tax|income taxes", "income tax"),
  concept("sales-tax", "sales tax", "sales tax|sales taxes", "sales tax|use tax"),
  concept(
    "rent-control",
    "rent control",
    "rent control|rent stabilization|rent cap",
    "rent control|rent stabilization|rent increase",
  ),
  concept("homelessness", "homelessness", "homelessness|homeless|unhoused", "homelessness|homeless|unhoused"),
  concept("eviction", "eviction", "eviction|evictions", "eviction|unlawful detainer"),
  concept(
    "climate-change",
    "climate change",
    "climate change|global warming|climate|greenhouse gas|carbon emissions",
    "climate change|greenhouse gas|carbon emission|climate resilience|global warming",
  ),
  concept("water-rights", "water rights", "water right|water rights", "water right"),
  concept("wildfire", "wildfire", "wildfire|wildfires", "wildfire|wildland fire|forest fire"),
  concept("plastics", "plastics", "plastic|plastics|single-use plastic", "plastic|polystyrene"),
  concept("recycling", "recycling", "recycling", "recycling|recyclable|extended producer responsibility"),
  concept(
    "electric-vehicles",
    "electric vehicles",
    "electric vehicle|electric car|ev|evs",
    "electric vehicle|zero emission vehicle|plug-in hybrid",
  ),
  concept(
    "oil-and-gas",
    "oil and gas drilling",
    "oil and gas|oil drilling|gas drilling",
    "oil and gas|oil well|gas well|hydraulic fracturing",
  ),
  concept(
    "health-insurance",
    "health insurance",
    "health insurance|health insurer",
    "health insurance|health insurer|health plan|health benefit plan",
  ),
  concept("medicaid", "Medicaid", "medicaid", "medicaid|medical assistance program"),
  concept(
    "drug-prices",
    "prescription drug prices",
    "prescription drug prices|prescription drug price|drug price|drug pricing|prescription costs",
    "drug price|drug pricing|prescription drug cost|pharmacy benefit manager|prescription drug affordability",
  ),
  concept(
    "mental-health",
    "mental health",
    "mental health|behavioral health|mental illness",
    "mental health|behavioral health|mental illness",
  ),
  concept("opioids", "opioids", "opioid|opioids", "opioid|fentanyl|naloxone", { wider: ["controlled-substances"] }),
  concept("telehealth", "telehealth", "telehealth|telemedicine", "telehealth|telemedicine"),
  concept("nursing-homes", "nursing homes", "nursing home", "nursing home|skilled nursing|nursing facility"),
  concept(
    "vaccines",
    "vaccines",
    "vaccine|vaccination|immunization",
    "vaccine|immunization requirement|immunization information|immunization record|school immunization|required immunization",
    { combined: ["vaccine", "immunization"], headings: ["vaccine", "vaccination", "immunization"] },
  ),
  concept(
    "transgender-rights",
    "transgender people",
    "transgender|transgender rights|trans rights",
    "transgender|gender-affirming care|gender identity|gender transition|biological sex",
  ),
  concept(
    "death-penalty",
    "death penalty",
    "death penalty|capital punishment",
    "death penalty|capital punishment|lethal injection",
  ),
  concept(
    "policing",
    "policing",
    "policing|police|police reform",
    "police|peace officer|law enforcement officer|law enforcement agency",
  ),
  concept("bail", "bail", "bail|cash bail|bail reform", "bail|pretrial release|pretrial detention"),
  concept(
    "sentencing",
    "criminal sentencing",
    "sentencing|criminal sentencing",
    "sentencing|mandatory minimum|criminal sentence",
  ),
  concept("parole", "parole", "parole", "parole"),
  concept(
    "sexual-assault",
    "sexual assault",
    "sexual assault|sexual violence|rape",
    "sexual assault|rape|sexual violence",
  ),
  concept(
    "data-privacy",
    "data privacy",
    "data privacy|consumer privacy|privacy rights|data protection|personal data",
    "data privacy|consumer privacy|personal data|consumer data|data protection",
  ),
  concept("social-media", "social media", "social media", "social media"),
  concept(
    "kids-online",
    "children's online safety",
    "kids online safety|kids' online safety|children's online safety|child online safety|online child safety",
    "online safety|age verification|age-appropriate design|minor social media",
  ),
  concept("cybersecurity", "cybersecurity", "cybersecurity|cyber security", "cybersecurity|ransomware|cyber attack"),
  concept(
    "cryptocurrency",
    "cryptocurrency",
    "cryptocurrency|crypto|digital asset|virtual currency|bitcoin",
    "cryptocurrency|digital asset|stablecoin|blockchain|virtual currency|bitcoin",
  ),
  concept(
    "consumer-lending",
    "consumer lending",
    "consumer lending|consumer loan|payday lending|payday loan",
    "payday loan|consumer loan|installment loan|small loan|deferred presentment",
  ),
  concept("insurance", "insurance", "insurance", "insurance|insurer"),
  concept(
    "school-funding",
    "school funding",
    "school funding|public school funding|education funding|school finance",
    "school funding|school finance|education funding|school aid|per pupil",
  ),
  concept(
    "tuition",
    "college tuition",
    "college tuition|tuition|higher education tuition|university tuition",
    "tuition",
  ),
  concept("child-care", "child care", "child care|childcare|day care|daycare", "child care|childcare|day care"),
  concept(
    "teacher-pay",
    "teacher pay",
    "teacher pay|teacher salary|teacher salaries",
    "teacher salary|teacher pay|teacher compensation|educator salary",
  ),
  concept("broadband", "broadband", "broadband|high-speed internet|internet access", "broadband|high-speed internet"),
  concept("drones", "drones", "drone|unmanned aircraft|uav", "drone|unmanned aircraft|unmanned aerial"),
  concept(
    "autonomous-vehicles",
    "autonomous vehicles",
    "autonomous vehicle|self-driving car|self-driving|driverless car|robotaxi",
    "autonomous vehicle|self-driving|driverless|automated vehicle|automated driving",
  ),
  concept(
    "transportation-funding",
    "transportation funding",
    "transportation funding|highway funding|road funding",
    "transportation funding|highway fund|transportation fund|motor fuel tax|gas tax",
  ),
  concept("veterans", "veterans", "veteran|veterans", "veteran"),
  concept("agriculture", "agriculture", "agriculture|farming|farmers", "agricultural|farmer|livestock|crop"),
  concept(
    "food-labels",
    "food labels",
    "food label|food labeling|food labelling|nutrition label",
    "food label|food labeling|nutrition label|ingredient label",
    { wider: ["food-service"] },
  ),
  concept(
    "animal-welfare",
    "animal welfare",
    "animal welfare|animal cruelty|animal abuse",
    "animal welfare|animal cruelty|animal abuse|cruelty to animals|puppy mill",
  ),
  concept(
    "redistricting",
    "redistricting",
    "redistricting|gerrymandering|reapportionment",
    "redistricting|reapportionment|gerrymander",
  ),
  concept(
    "campaign-finance",
    "campaign finance",
    "campaign finance|campaign contribution|political contribution|political donations",
    "campaign finance|campaign contribution|political contribution|political action committee|campaign expenditure",
  ),
  concept("lobbying", "lobbying", "lobbying|lobbyist", "lobbying|lobbyist"),
  concept("noise", "noise", "noise|noise ordinance", "noise", LOCAL),
  concept(
    "parking",
    "parking",
    "parking",
    "parking space|parking lot|parking facility|parking permit|parking garage|motor vehicle parking",
    { local: true, combined: ["parking"], headings: ["parking"] },
  ),
  concept(
    "building-codes",
    "building codes",
    "building code|construction code",
    "building code|construction code|building permit|fire code",
    LOCAL,
  ),
  concept(
    "cottage-food",
    "cottage food",
    "cottage food|home kitchen|homemade food|home baking",
    "cottage food|homemade food|home kitchen|home bakery",
    { wider: ["food-service"] },
  ),
  concept(
    "cosmetology",
    "barbers and cosmetology",
    "barbers and cosmetology|barber|cosmetology|hair salon|hairdresser|hair braiding",
    "barber|cosmetology|cosmetologist|hair braiding|esthetician",
    { wider: ["occupational-licensing"] },
  ),
  concept(
    "tattoos",
    "tattoos",
    "tattoo|tattoos|tattoo parlor|body art",
    "tattoo|body art|body piercing",
    { wider: ["occupational-licensing"] },
  ),
  concept(
    "deepfakes",
    "deepfakes",
    "deepfake|deep fake|synthetic media",
    "deepfake|deep fake|synthetic media|digital replica",
    { wider: ["ai"] },
  ),
  concept(
    "cell-phones",
    "cell phones",
    "cell phone|cellphone|mobile phone|smartphone",
    "cell phone|cellphone|smartphone|mobile phone|wireless communication device|personal electronic device",
  ),
  concept("physicians", "doctors", "doctor|physician", "physician|doctor|medical practitioner"),
  concept("raw-milk", "raw milk", "raw milk|unpasteurized milk", "raw milk|unpasteurized milk", { wider: ["dairy", "food-service"] }),
  concept("dairy", "dairy", "dairy|milk", "dairy|milk product|creamery|raw milk|fluid milk"),
  concept(
    "food-service",
    "food service and food safety",
    "food service|restaurant|food establishment|food safety",
    "food service establishment|food establishment|retail food|food safety|restaurant inspection|food handler",
    { combined: ["food service", "food establishment", "restaurant", "food safety"] },
  ),
  concept("small-business", "small business", "small business", "small business"),
  concept(
    "occupational-licensing",
    "occupational licensing",
    "occupational licensing|occupational license|professional licensing|professional license",
    "occupational license|occupational licensing|professional license|professional licensing",
  ),
  concept("consumer-protection", "consumer protection", "consumer protection", "consumer protection|deceptive trade practice"),
  concept(
    "controlled-substances",
    "controlled substances",
    "controlled substance|illegal drugs",
    "controlled substance|controlled dangerous substance|schedule i",
  ),
  concept("banking", "banking", "banking|banks", "financial institution|banking institution|commercial bank|community bank|bank holding|banking law"),
];
