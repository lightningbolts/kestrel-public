// A name a source prints all in capitals, in normal case for reading (K-1049, decision 0918): "SUMMIT
// HEALTH NETWORK, INC." is shown as "Summit Health Network, Inc.". Only for display: what is stored,
// matched and searched stays as the source prints it.
//
// It is careful rather than complete. Capitals are also how an abbreviation is written, and a wrong
// "Seiu" or "Afscme" is worse than capitals. So a name changes only when every word of it is known to be a
// word or a known abbreviation; with one word in doubt the whole name is left as printed. A name with any
// small letter is the source's own spelling and is never touched. Server only: the lists stay out of
// the browser's bundles.

const set = (words: string): ReadonlySet<string> => new Set(words.trim().split(/\s+/));

/** Small letters inside a name, never first or last. */
const SMALL = set("OF THE AND FOR IN ON AT TO BY OR A AN AS WITH FROM");

/** After one of these an "A" is the word, not an initial. */
const LEADS_TO_A = set("OF FOR IN ON AT TO AS WITH FROM");

/** Written short with only a first capital. */
const SHORT = set("INC CORP LTD CO COS ASSN ASSOC DEPT INTL NATL BROS JR SR ST MT FT DR MR MRS MS DIST DISTS GOVT COMM UNIV");

/** Known abbreviations with a vowel (one without is an abbreviation as it stands), kept in capitals. */
const CAPITALS = set(`
  USA US UK EU UN PAC NA AG SA NE SE AI TV DBA FKA AKA II III IV VI VII VIII IX XI AFL CIO UAW UPS IBM EPA AIA AMA ADA AAA ABA
  AARP ACLU AFSCME AFT NEA SEIU IBEW UFCW NAACP NAIOP NRECA PHRMA ASPCA AHIP IUOE ILWU IATSE UNITE CTIA CVS ACT
  LLLP GMBH USAA AFLAC GEICO NASCAR UNICEF CALPERS NYSERDA`);

/**
 * Short words that are words. A longer one is told by its spelling; one of three to six letters looks
 * just like an abbreviation, so it has to be here.
 */
const WORDS = set(`
  NEW SAN LOS LAS OUR OLD ONE TWO SIX TEN ALL ANY ART AIR BAY BIG BOX BUS CAR CITY DAY DRY EGG END EYE FAR FUN GAS GIG HOT ICE JOB KEY KID KIDS LAB LABS LAW LOW MAN MEN OIL
  OUT OWN PET RAW RED SEA SKY SUN TAX TEA TOP TOY VAN WAR WAY WEB WET YES YOU ACE AGE AID
  LEE KIM TOM TIM JIM JOE BOB BEN DAN DON RON RAY ROY SAM TED ANN SUE AMY EVA MAX LEO IAN JON KEN
  ABLE ACRE AREA ARMY ARTS AUTO BABY BACK BALL BAND BANK BARK BASE BEAR BEEF BEER BELL BEST BIKE BIRD BLUE BOAT BODY BOLD BOND BONE BOOK BOYS BREW BUSH BUSY CALL CAMP CARD CARE CARS CASE CASH
  CAVE CELL CHEF CITY CLAY CLUB COAL COAST COLD COOK COOL COPY CORE CORN CREW CROP CURE DAIRY DATA DEAF DEAL DEEP DEER DESK DOCK DOOR DOWN DRUG EACH EARL EAST EASY EDGE ELMS ETHICS FACE FACT FAIR FARM
  FAST FILM FIRE FIRM FISH FIVE FLAG FOLK FOOD FOOT FORD FORT FOUR FREE FUEL FULL FUND GAME GIFT GIRL GIVE GLEN GOAL GOAT GOLD GOLF GOOD GRID GROW HALF HALL HAND HARD HEAD HEAT HELP HEMP HIGH HILL HOME HOPE HOST HOUR
  HUNT IDEA IRON ISLE JACK JOBS JOHN JUMP JUST KEEP KIDS KIND KING LADY LAKE LAND LANE LAST LEAD LEAF LEAN LIFE LIFT LIKE LINE LINK LION LIVE LOAN LOCK LONG LOVE MAIL MAIN MAKE MANY MARK MARY MATH MEAL MEAT MILE MILK MILL MIND MINE MOON MORE MOVE
  NEED NEWS NEXT NINE NOBLE NORTH ONLY OPEN OVER PACE PAGE PAIN PARK PART PASS PATH PAUL PEAK PEER PINE PIPE PLAN PLAY PLUS POND POOL PORT POST PURE RACE RAIL RAIN REAL RENT REST RICE RIDE RING RISE RISK ROAD ROCK ROOF ROOT ROSE RUBY RUTH SAFE SAGE SALE SALT SAND SAVE SEED SELF SHIP SHOP
  SIGN SITE SNOW SOIL SONG SONS STAR STAY STEP SURE TALK TEAM TECH THIS THEIR TIDE TILE TIME TREE TRUE TWIN UNIT VETS VIEW VINE VOTE WALL WARD WATER WAVE WELL WEST WILD WIND WINE WING WISE WOLF WOOD WORK YARD YEAR YORK YOUR YOUTH ZERO ZONE
  GARY GREG MIKE MARK ERIC KARL CARL KURT NEIL PAUL PETE PHIL RICK ROSS RYAN SCOTT SEAN TODD TONY ANNA JANE JEAN JILL JOAN JOSH JUNE KATE LISA LORI LYNN NINA SARA TINA ADAM ALAN ANDY BILL BRAD CHAD DALE DAVE DAVID DEAN DOUG
  ACCESS ACTION ACTIVE AFFAIR AFRICA ALWAYS ARCTIC ARTIST ASSET ASSETS AUTHOR BANKER BANKS BORDER BUREAU CAMPUS CANADA CANCER CHURCH COFFEE COLONY COPPER CORNER COTTON DALLAS DEGREE DENVER ENGINE EUROPE EXPERT EXPORT FIBER FINISH FISHER FLYING GENDER GROCER HUDSON IMPORT INJURY ITALY
  JERSEY JEWISH KOREAN LITTLE LIVES MAYORS MERGER MINERS MUTUAL NORMAL NORWAY ONLINE PALACE PARADE PAYDAY PERMIT REMOTE REPORT RESORT RETURN RUBBER SEARCH SHERIFF SIGNAL SOURCE SUGAR SUNSET SURVEY TENANT TIMES URGENT VENDOR VESSEL VISUAL WEALTH WEEKLY WRITER
  ADULT AGING AGENCY ALASKA ALLIED ALPHA AMAZON ANGEL ANIMAL APPLE AUDIO AUTISM AWARE BAKER BASIC BASIN BEACH BETTER BLACK BLIND BLOCK BLOOD BOARD BOEING BOTTLE BRAIN BRAND BREAD BREWER BRIDGE BRIGHT BROWN BUDGET BUILD BUTTE CABLE CANCER CANNON CARBON CARGO CARING CARTER CASINO CATTLE
  CAUSE CEDAR CENTER CENTRE CHAIN CHANGE CHARGE CHILD CHINA CHOICE CHURCH CIRCLE CIVIC CIVIL CLAIMS CLARK CLEAN CLEAR CLIENT CLINIC CLOUD COMMON CORAL COUNTY COURT CREDIT CREEK CROSS CROWN CRYPTO CUSTOM DAKOTA DANIEL DEALER DEALERS DEFENSE DELTA DENTAL DESERT DESIGN DEVICE DIGITAL DIRECT DISTRICT DOCTOR DOMINION DRIVE DRIVER
  EAGLE EARLY EARTH EIGHT ELDER ELITE ENERGY EQUAL EQUITY ESTATE EVENT EVERY EXCEL EXPRESS FAITH FAMILY FARMER FARMS FIELD FIGHT FINAL FIRST FLEET FLIGHT FLOOD FLORAL FOCUS FOODS FORCE FOREST FORUM FOSTER FRAME FRESH FRIEND FRONT FRUIT FUNDS FUTURE GAMING GARDEN GENERAL GEORGE GIRLS GLASS GLOBAL GLOBE GOLDEN GRAIN GRAND GRANT GRAPE GREAT GREEN GROUND GROUP GROVE GROWTH GUARD GUIDE
  HARBOR HARRIS HAWAII HEALTH HEART HEAVY HEMP HOMES HONDA HONOR HORSE HOTEL HOTELS HOUSE HUMAN HUNTER IDAHO IMAGE IMPACT INCOME INDIAN INDIANA INDOOR INFANT INLAND INNER INSURE INTEL ISLAND JAMES JOINT JONES JUDGE JUNIOR JUSTICE KANSAS KIDNEY LABOR LAKES LARGE LASER LATIN LATINO LEADER LEAGUE LEARN LEGACY LEGAL LENDER LEVEL LEWIS LIGHT LINEN LINES LIQUOR LIVING LOCAL LODGE LOGIC LOWER LUMBER LUNCH
  MAJOR MAKER MAPLE MARCH MARINE MARKET MARTIN MASON MASTER MEDIA MEDICAL MEDICINE MEMBER MENTAL METAL METRO MIAMI MIDDLE MILES MILLER MINING MOBILE MODEL MODERN MONEY MOORE MORAN MORRIS MOTOR MOTORS MOUNT MOVING MURRAY MUSEUM MUSIC NATION NATIVE NATURE NEVADA NIGHT NORTH NORTON NURSE NURSES OCEAN OFFICE OLDER OLIVE OLYMPIC OPTION ORANGE ORDER OREGON ORGAN OTHER OUTDOOR OWNERS
  PANEL PAPER PARENT PARKS PARTY PATIENT PEACE PEARL PENSION PEOPLE PFIZER PHARMA PHONE PHOTO PILOT PIONEER PLACE PLAIN PLANET PLANT PLAZA POINT POLICE POLICY POLISH PORTER POTATO POULTRY POWER PRIDE PRIME PRINT PRISON PROJECT PROUD PUBLIC PUGET PURPLE QUAIL QUALITY QUEST QUICK RACING RADIO RAINBOW RANCH RAPID REALTY RECORD REFORM REFUSE REGION RELAY RELIEF RENEW RENTAL REPAIR RESCUE RETAIL RETIRED RIDGE RIGHT RIGHTS RIVER RIVERS ROBERT ROCHE ROCKY ROUND ROUTE ROYAL RURAL
  SAFETY SALES SALMON SCHOOL SEATTLE SECOND SECURE SECTOR SELECT SENIOR SEVEN SEXUAL SHARED SHARP SHELL SHORE SIERRA SILVER SIMPLE SINGLE SKILL SKILLS SLEEP SMALL SMART SMITH SMOKE SOCIAL SOCIETY SOLAR SOUND SOUTH SPACE SPEECH SPIRIT SPORT SPORTS SPRING STAFF STAGE STATE STATES STEEL STONE STORE STORES STORM STREET STRONG STUDIO STUDY SUITE SUMMIT SUPER SUPPLY SURETY SURREY SWEET SYSTEM TACOMA TARGET TEMPLE TEXAS THOMAS THREE TIMBER TITLE TOBACCO TODAY TOTAL TOWER TOWNS TRACK TRADE TRAIL TRAIN TRAVEL TREES TRIAL TRIBAL TRIBE TRIBES TRUCK TRUST TURNER TYLER ULTRA UNION UNIONS UNITED UNITY UPPER URBAN
  VALLEY VALUE VAPOR VEGAS VERDE VIDEO VILLA VIRGIN VISION VISIT VITAL VOICE VOTERS WAGON WALKER WALTER WARREN WASTE WATCH WEAVER WEIGHT WHEAT WHEEL WHITE WILSON WINDOW WINTER WISDOM WITHIN WOMAN WOMEN WOODS WORKER WORKS WORLD WRIGHT YAKIMA YELLOW YOUNG`);

/** Names with a capital inside, which spelling cannot tell. */
const SPELLED: Record<string, string> = Object.fromEntries(
  "FedEx UnitedHealth UnitedHealthcare PacifiCorp ExxonMobil CenturyLink LabCorp PayPal YouTube LinkedIn DoorDash AstraZeneca GlaxoSmithKline BioMarin JPMorgan BlueCross BlueShield TikTok AutoZone PetSmart GitHub OpenAI MobiLoans DuPont LaSalle CenterPoint MultiCare EvergreenHealth"
    .split(" ")
    .map((w) => [w.toUpperCase(), w]),
);

/** Two known words written as one that have no capital inside. Any other pair may ("LifeCenter"). */
const JOINED = set(`
  NETWORK NETWORKS AUTOMOBILE AUTOMOBILES AUTOMOTIVE BIOLOGIC BIOLOGICS CORNERSTONE CIVILIAN PROPERTY PROPERTIES COPYRIGHT EVERYONE EVERYBODY
  HEALTHCARE HOMEOWNERS HOMEOWNER LANDOWNERS LANDOWNER HOMECARE CHILDCARE NORTHWEST NORTHEAST SOUTHWEST SOUTHEAST MIDWEST NORTHSIDE SOUTHSIDE
  EASTSIDE WESTSIDE RAILROAD RAILROADS WATERSHED WATERWAYS WATERFRONT GREENHOUSE WAREHOUSE FIREFIGHTERS FIREARMS WORKFORCE WORKPLACE SPORTSMEN HIGHWAY
  LONGSHORE NEWSPAPER NEWSPAPERS CLEARWATER LAKEWOOD REDWOOD OAKLAND CLEVELAND PORTLAND MARYLAND BLACKSTONE BLACKROCK WHITEWATER FARMLAND WOODLAND
  WOODLANDS TIMBERLAND CASTLEROCK COMMONWEALTH COMMONWEALTHS TIMBERLINE HOMELAND LIFESTYLE BASEBALL FOOTBALL SOFTWARE HARDWARE WHOLESALE
  WHOLESALERS PARTNERSHIP MEMBERSHIP LEADERSHIP CARDINAL PASSPORT AIRPORT SEAPORT CARPENTERS CARPENTER`);

/** Short pieces of such names that are not words by themselves here. */
const PIECES = set("NET SOFT MED BIO TEL VET PRO");

/** Endings that make one ordinary word of two ("COURTHOUSE", "DEALERSHIP", "COTTONWOOD"). */
const ONE_WORD = /(?:ABLE|AGE|SHIP|SHIPS|MAN|MEN|WOMAN|WOMEN|HOUSE|HOUSES|YARD|YARDS|WARD|LAND|LANDS|BOARD|BOARDS|NESS|FIELD|WOOD|STONE|SMITH|SMITHS|ATION|WAY|WAYS|ROAD|ROADS)$/;

/** Whether a word is two words written as one, so it may have a capital inside. */
function joined(w: string): boolean {
  if (ONE_WORD.test(w)) return false;
  for (let i = 3; i <= w.length - 3; i++) {
    const [a, b] = [w.slice(0, i), w.slice(i)];
    const [first, second] = [WORDS.has(a), WORDS.has(b)];
    if ((first || PIECES.has(a)) && (second || PIECES.has(b))) return true;
    // A long word beside a known one of five letters or more ("MERCURYDELTA").
    if ((first && i >= 5 && spellsWord(b)) || (second && b.length >= 5 && spellsWord(a))) return true;
  }
  return false;
}

/** Whether seven letters or more spell a word: an abbreviation that long almost never can be said. */
function spellsWord(w: string): boolean {
  if (w.length < 7 || /^(?:US[^UE]|NYS|CAL[^IEDLV])/.test(w)) return false;
  if (!/^(?:[AEIOUY]|[B-DF-HJ-NPR-TV-XZ][AEIOUY]|QU|(?:[BCFGKPS]L|[BCDFGKPTW]R|[CGPRSTW]H|S[CKMNPTWQ]|SC[HR]|S[PT]R|SPL|SHR|THR|KN|GN|TW|DW)[AEIOUY])/.test(w)) return false;
  return !/[B-DF-HJ-NP-TV-XZ]{5}|[AEIOU]{4}|([A-Z])\1\1|[^U]Q[^U]/.test(w);
}

const title = (w: string): string => w[0]! + w.slice(1).toLowerCase();

/** One run of capitals in normal case, or null when it is in doubt. */
function word(w: string, inside: boolean, alone: boolean, before: string): string | null {
  // A letter alone is an initial ("JOHN A SMITH"), except "a" after a word that leads into it ("FOR A BETTER STATE").
  if (w.length === 1) return inside && w === "A" && LEADS_TO_A.has(before) ? "a" : w;
  if (SMALL.has(w)) return inside ? w.toLowerCase() : w === "THE" || w === "FOR" || w === "WITH" || w === "FROM" ? title(w) : null;
  if (SHORT.has(w)) return alone ? null : title(w);
  if (CAPITALS.has(w)) return w;
  if (SPELLED[w]) return SPELLED[w];
  if (WORDS.has(w) || (!alone && JOINED.has(w))) return title(w);
  if (/^MAC(?:[BDFGKLMNPQT])/.test(w) || joined(w)) return null;
  // Two letters are initials or a state; no vowel, and it cannot be a word.
  if (w.length === 2 || (w.length <= 6 && !/[AEIOUY]/.test(w))) return w;
  if (/^MC[A-Z]{4}/.test(w) && /^MC(?:[AEIOU]|[B-DF-HJ-NP-TV-Z][AEIOUY]|[BCDFGKPT][LR]|QU)/.test(w)) return `Mc${title(w.slice(2))}`;
  return !alone && spellsWord(w) ? title(w) : null;
}

export function nameCase(name: string): string {
  if (/\p{Ll}/u.test(name) || !/[A-Z]{2}/.test(name) || /[^\x00-\x7F’‘–—]/.test(name)) return name;
  const chunks = name.trim().split(/\s+/);
  const wordy = (name.match(/[A-Z]{2,}/g) ?? []).length;
  const out: string[] = [];
  for (const [i, chunk] of chunks.entries()) {
    // "AT&T", "R&D", "U.S.", "(AWB)" and "3M" are kept as printed.
    const bare = chunk.replace(/^[("']+|[)"',.;:]+$/g, "");
    if (/^[A-Z]{1,3}(?:&[A-Z]{1,3})+$/.test(bare) || /^(?:[A-Z]\.)+[A-Z]?$/.test(bare) || (/^\([A-Z]+\),?$/.test(chunk) && !WORDS.has(bare))) {
      out.push(chunk);
      continue;
    }
    // A small word is small only between two others: after a comma or at an end it may be a state.
    const inside = i > 0 && i < chunks.length - 1 && !/[,.(:;–—/-]$/.test(chunks[i - 1]!) && bare === chunk;
    let doubt = false;
    const cased = chunk.replace(/\d+(?:ST|ND|RD|TH)\b|[A-Z]*\d[A-Z\d]*|(?<=[A-Z]['’])S\b|[A-Z]+/g, (w) => {
      if (/^\d+(?:ST|ND|RD|TH)$/.test(w) || (w === "S" && /['’]S/.test(chunk))) return w.toLowerCase();
      if (/\d/.test(w)) return w;
      const c = word(w, inside, wordy < 2, chunks[i - 1] ?? "");
      if (c === null) doubt = true;
      return c ?? w;
    });
    if (doubt) return name;
    out.push(cased);
  }
  return out.join(" ");
}

/** A lobbying or sign-in event's payload with its organizations' names as shown (K-1098). */
export function casedOrgs<T>(payload: T): T {
  const orgs = (payload as { orgs?: unknown } | null)?.orgs;
  if (!Array.isArray(orgs)) return payload;
  return { ...payload, orgs: orgs.map((o: { name?: unknown }) => (typeof o?.name === "string" ? { ...o, name: nameCase(o.name) } : o)) };
}

/**
 * A stored alert line about a filing, "New lobbying filing by NAME for CLIENT, period starting …",
 * with its names as shown (K-1098). The template's words are small letters, so inside a name in
 * capitals its own "for" or "by" never splits it.
 */
export const casedFiling = (line: string): string =>
  line
    .split(/( by | for |, period starting |\. Newly named .*$)/)
    .map(nameCase)
    .join("");

/** A stored alert with its names as shown: only one about lobbying, whose title is the name. */
export const casedAlert = <T extends { path: string; title: string; detail: string }>(r: T): T =>
  r.path.startsWith("/lobbying/") ? { ...r, title: nameCase(r.title), detail: casedFiling(r.detail) } : r;
