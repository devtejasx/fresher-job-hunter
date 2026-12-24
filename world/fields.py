"""Which field a company belongs to: finance, IT service based, IT product based ...

Wikidata says what a company is in five places: its type ("bank"), its industry
("e-commerce"), one line about it, what it makes, and its name. Every place that
says something gets votes, and the field with the most votes wins.

    field_of(about="Indian information technology services company") -> "it-services"
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Field:
    key: str            # in the web address: /company-list?field=banks
    name: str
    group: str          # key of its group


@dataclass(frozen=True)
class Group:
    key: str
    name: str
    about: str
    fields: tuple[Field, ...]


def _group(key: str, name: str, about: str, **fields: str) -> Group:
    return Group(key, name, about, tuple(Field(k.replace("_", "-"), label, key) for k, label in fields.items()))


# In the order the site shows them.
GROUPS: tuple[Group, ...] = (
    _group("finance", "Finance", "Banks, insurance, payments and investing.",
           banks="Banks", insurance="Insurance", payments="Fintech and payments",
           investing="Investment and funds", other_finance="Other finance"),
    _group("it-service", "Service-based IT", "They build and run technology for other companies.",
           it_services="IT services and consulting", web_agencies="Web and app agencies",
           outsourcing="Outsourcing and call centres"),
    _group("it-product", "Product-based IT", "They make their own software, apps and devices.",
           software="Software", internet="Internet and apps", online_shops="Online shops and marketplaces",
           games="Games", ai="AI and robots", security="Cybersecurity", cloud="Cloud and hosting",
           hardware="Computers and electronics", chips="Chips"),
    _group("business", "Consulting and business services", "Advice, law, accounting, hiring and marketing.",
           consulting="Consulting", law="Law and accounting", hiring="Hiring and staffing",
           marketing="Marketing and design", business_services="Other business services"),
    _group("health", "Health", "Medicines, medical devices and care.",
           pharma="Medicines and biotech", medical="Medical devices", care="Hospitals and care"),
    _group("vehicles", "Cars and vehicles", "Carmakers, bikes and the parts inside them.",
           cars="Carmakers and vehicles", car_parts="Car parts and services"),
    _group("aerospace", "Aircraft, space and defence", "Planes, rockets, satellites and defence.",
           aircraft="Aircraft and space", defence="Defence"),
    _group("energy", "Energy and utilities", "Oil, gas, electricity and water.",
           oil="Oil and gas", power="Electricity", renewables="Renewable energy", water="Water, waste and city services"),
    _group("telecoms", "Telecom", "Phone networks and internet access.",
           telecom="Phone networks and internet access"),
    _group("industry", "Factories and materials", "Machines, chemicals, metals and everything made in factories.",
           machines="Machines and engineering", chemicals="Chemicals and plastics", metals="Metals and mining",
           textiles="Textiles and paper", manufacturing="Other manufacturing"),
    _group("building", "Building and property", "Construction, architecture and real estate.",
           construction="Construction", property="Real estate", architecture="Architecture"),
    _group("transport", "Transport and logistics", "Airlines, trains, ships and deliveries.",
           airlines="Airlines and airports", rail_bus="Trains and buses", shipping="Shipping", logistics="Logistics and post"),
    _group("shopping", "Shops and brands", "Shop chains, fashion, cosmetics and things for the home.",
           shops="Shops and supermarkets", fashion="Fashion", beauty="Cosmetics", home="Home, toys and sports goods"),
    _group("food-drink", "Food and drink", "Food makers, drinks and restaurant chains.",
           food="Food", drinks="Drinks", restaurants="Restaurant chains"),
    _group("media", "Media and entertainment", "News, books, film, television and music.",
           publishing="Books, news and magazines", film="Film and television", music="Music and shows"),
    _group("free-time", "Travel and leisure", "Hotels, travel agencies, sport and free time.",
           travel="Hotels and travel", leisure="Sport and leisure"),
    _group("education", "Learning and research", "Online courses, training and research companies.",
           learning="Courses and training", research="Research and laboratories"),
    _group("land", "Farming and forestry", "Crops, animals, fishing and wood.",
           farming="Farming, fishing and forestry"),
    _group("groups", "Groups with many businesses", "Conglomerates and holding companies.",
           conglomerates="Conglomerates and holding companies"),
    _group("not-stated", "Other companies", "Companies whose field is not stated.",
           other="Field not stated"),
)
FIELDS: dict[str, Field] = {field.key: field for group in GROUPS for field in group.fields}
OTHER = "other"

# What each field sounds like. Every part starts at the beginning of a word. The
# first line that fits a text counts, so the special ones come before the general
# ones ("video game" before "software").
_RULES: tuple[tuple[str, str], ...] = (
    ("games", r"video ?gam(es?|ing)|computer games?|game (developer|studio|development|industry|engine|company|publisher)|mobile games?|e-?sports?\b|online gam(e|ing)|gaming (company|studio)"),
    ("hardware", r"gaming (hardware|computer|laptop|peripheral)|computer (hardware|manufactur|storage|peripheral)|consumer electronics|mobile phone (manufactur|industry|maker)|smartphone|camera"),
    ("architecture", r"architect(ure|ural|s)?\b(?!.*(software|enterprise))|urban plan|landscape archit"),
    ("law", r"law (firm|office)|legal (services|firm|industry|advi)|solicitors|notar|patent (firm|attorney)|account(ing|ancy|ants?)\b|audit(ing|or)?\b|tax advis|bookkeeping"),
    ("payments", r"fin-?tech|financial tech|payments?\b|mobile (wallet|bank)|digital (wallet|bank)|crypto|blockchain|bitcoin|crowdfund|peer-to-peer lending|buy now|remittance|money (transfer|order)|neobank|electronic money|(electronic|online|stock) trading|stockbro|brokerage|credit cards?|card (scheme|issuer)"),
    ("insurance", r"insur|reinsur|assurance|underwrit|versicherung"),
    ("banks", r"banks?\b|banking|banc[ao]\b|banque|bankin|sparkasse|credit union|building society|savings (and|bank)|raiffeisen|microfinance|volksbank"),
    ("investing", r"private equity|venture capital|hedge fund|asset manage|investment (manage|fund|trust|firm|industry|compan)|investing|wealth manage|mutual fund|pension fund|sovereign wealth|fund manage|(startup|business|seed) (accelerator|incubator)|unit trust|investor"),
    ("other-finance", r"stock exchange|financ|credit (rating|institution|bureau|service)|leasing|lend(er|ing)|loans?\b|mortgage|securities\b|bourse|debt collect|pawn|investment"),
    ("hiring", r"recruit|staffing|employment (agency|agencies|service|website|placement)|temporary (work|employment|staff)|human resource|executive search|headhunt|job (board|search|portal|website)|talent acquisition|payroll"),
    ("outsourcing", r"(business process )?outsourc|call cent|contact cent|customer (experience|care) (company|provider|outsourc|manage)|bpo\b|back.office|telemarketing|knowledge process"),
    ("web-agencies", r"web (design|development|agency|studio)|website (design|development)|digital (agency|studio|product (agency|studio))|app development|interactive agency|mobile (app|application) development"),
    ("it-services", r"(information technology|it|technology|computer|digital|software|cloud|data|tech|ict) (and (business|engineering) )?(consult\w*|services?|solutions?|service management|integrat\w+)\b|consult\w*,? (and )?(information )?technology|systems? integrat|managed services?|digital transformation|software engineering serv|it company|computer facilities"),
    ("security", r"cyber ?-?(security|defen[cs]e)|(computer|information|network|internet|data|cloud) security|anti-?virus|security software|encryption|identity management"),
    ("ai", r"artificial intelligence|artifical intelligence|machine learning|ai (company|lab|startup|research|software|model|assistant|industry|platform|agent)|generative ai|robot|computer vision|speech recognition|autonomous (vehicle|driving|car)|self-driving|unmanned aerial|drones?\b"),
    ("chips", r"semiconductor|integrated circuit|microprocessor|chip ?(maker|manufactur|design)|fabless|foundry company|microelectronic|microchip|microcontroller|processor (design|manufactur)"),
    ("cloud", r"cloud (comput|stor|infra|platform|hosting|service)|web hosting|hosting\b|data cent|domain (name )?regist|content delivery|colocation|server farm|cloud-based (data|infra)|file hosting"),
    ("online-shops", r"e-?commerce|online (shop|retail|store|marketplace|market\b|auction|grocer|pharmac|book|fashion)|electronic commerce|mail.order|internet retail|shopping (website|platform|app)|b2b marketplace"),
    ("learning", r"education(al)? tech|ed-?tech|e-learning|online (learning|education|course|tutor)|tutoring|test prepar|training (company|provider)|driving school|educational services|learning platform|education (company|industry|provider)|language (learning|school)|professional training|education\b"),
    ("telecom", r"tele-?communications?|telecoms?\b|mobile (network|phone (operator|network|service)|operator|virtual|telephon)|internet (service provider|access|provider)|isp\b|broadband|cable (television (operator|provider|company)|operator|tv (operator|provider))|telephone|satellite (television|internet|communication|operator)|wireless (carrier|service|network|communication)|telephony|fibre|fiber.optic|cellular|telco"),
    ("film", r"(television|tv|cable|specialty) (channel|network|station|series|production|company|broadcast)|television\b|broadcast|film|movie|cinema|animat|anime\b|video (production|distribut)|production company|visual effects|post-production|documentary|entertainment|media (production|company|conglomerate|group|industry)|mass media|radio\b|audiovisual"),
    ("internet", r"social (media|network)|search engine|internet|dot-com|web (portal|application|service|company|2\.0)|online (service|platform|dating|communit|portal|travel|media|company|advert|video|food|classified)|streaming|video on demand|video[- ]sharing|mobile app|food delivery|ride-?(hailing|sharing)|ridesharing|car-?sharing|scooter-sharing|bicycle-sharing|vehicle for hire|transportation network|sharing economy|website|podcast|instant messag|gig economy|super-?app|quick.commerce"),
    ("software", r"software|saas\b|computer program|application development|operating system|databases?\b|erp\b|enterprise resource|business intelligence|analytics|big data|computer-aided|open.source|information systems?|programming|proptech|legal ?tech|martech|gis\b|virtual reality|augmented reality|simulation"),
    ("aircraft", r"aircraft|aerospace|aviation (industry|company|manufactur)|spacecraft|space(flight| (industry|technolog|company|launch|agency|tourism|exploration))|rocket|satellite|helicopter|airplane|aeroplane|avionic|aeronaut|launch (vehicle|service)|gliders?\b|jet engine|aero.?engine"),
    ("defence", r"defen[cs]e|arms (industry|manufactur|company|dealer|trade)|weapon|firearms?|ammunition|military|gunsmith|missile|armament|munition|guns?\b"),
    ("airlines", r"airlines?\b|airways\b|airport|air (carrier|transport|charter|cargo|travel|ambulance|taxi)|ground handling|charter flight|aviation\b|fixed-base operator"),
    ("rail-bus", r"railway|railroad|rail\b|bus(es)?\b|coach (operator|company)|public transport|tram(way)?s?\b|metro\b|rapid transit|transit (district|authority|agency|operator|system|company)|passenger (transport|train)|train operat|monorail|cable car|funicular|taxi|ropeway"),
    ("shipping", r"shipping|ferry|ferries|cruise|maritime|shipowner|port (operator|authority|company)|ships? (management|owner)|water transport|container line|towage|inland navigation|harbou?r"),
    ("car-parts", r"(auto(motive|mobile)?|car|vehicle|truck) (parts?|supplier|component|repair|service|dealer\w*|rental|aftermarket|body|electronics|accessor\w+)|tyres?\b|tires?\b|automotive (lighting|engineering|tuning)|coachbuild|spark plug|car wash"),
    ("cars", r"automobile|automotive|car (manufactur|maker|brand|company)|cars\b|motorcycle|scooter|vehicle|motor (company|vehicle)|bicycle|e-bike|truck (manufactur|maker)|bus manufactur|carmaker|motorhome|caravan|racing car|electric car|tractor|formula one"),
    ("logistics", r"logistic|freight|courier|postal|parcel|post\b|mail\b|truck(ing|age)\b|haulage|moving company|delivery\b|supply chain|warehous|transport(ation)?\b|forwarding|express (delivery|mail)|self.storage"),
    ("medical", r"medical (device|tech|equipment|instrument|imaging|supplies|diagnostic)|med-?tech|diagnostics?\b|hearing aid|dental (equip|product|implant)|orthop|prosthe|surgical|ophthalm|optical lens|eyewear|optician|contact lens|laboratory equipment|health tech"),
    ("care", r"hospitals?\b|health ?care|clinics?\b|nursing|elderly care|telemedicine|telehealth|dental (care|clinic|chain)|health\b|home care|medical\b|fertility|veterinary|rehabilitat|blood bank|weight (loss|management)"),
    ("pharma", r"pharmaceutic|pharma\b|biotech|biopharma|drugs?\b (compan|develop|manufactur|discover|maker)|vaccine|life sciences?|medicines?\b|genomic|genetic|gene therapy|homeopath|contract research|clinical (trial|research)|cannabis|nutraceut|dietary supplement|vitamin|biolog"),
    ("renewables", r"renewable|solar|photovolta|wind (power|turbine|energy)|geothermal|biofuel|biogas|hydropower|hydroelectric|clean energy|green energy|fuel cell|hydrogen"),
    ("oil", r"petroleum|oil\b (and|compan|industr|refin|field|explor|gas|&)|oilfield|oil\b|natural gas|gas (industry|company|station|distribut|suppl|utility|pipeline|field|and)|filling station|petrol|refiner(y|ies)|pipeline|lng\b|fuels?\b|lubricant|offshore|drilling"),
    ("power", r"electric(ity|al)? (power|util|suppl|generat|distribut|transmiss|compan|grid|trad|network|energy)|energy\b|power (compan|generat|suppl|utility|grid|distribut|transmission|industry)|nuclear|electricity|transmission system operator|distribution network operator|stadtwerk|district heating|public utilit|utilit(y|ies)\b|heat suppl"),
    ("water", r"water (util|suppl|treat|compan|manage|service|industry|and|collection)|waste|recycl|sewage|sanitation|environmental (service|technolog|engineer)|garbage|refuse\b|municipal compan|cleaning|pest control|funeral|cemetery"),
    ("restaurants", r"restaurant|fast.?food|pizzeria|pizza|caf[eé]s?\b|coffee ?(house|shop|chain|company)|cafeteria|food ?service|catering|canteen|gastronom|hamburger|bakery chain|horeca|ice cream parlou?r|donut|doughnut|sandwich|quick service|bubble tea"),
    ("drinks", r"(micro)?brew(ery|eries|ing|er|pub)|beers?\b|win(e|es|ery|eries)\b|winemak|distiller|whisk(e)?y|vodka|rum\b|gin\b|spirits?\b|champagne|beverage|soft drink|drinks?\b|juice|(mineral|bottled) water|alcohol|cider|sake\b|vineyard|tea\b|liqueur|cognac|brandy|sparkling|coffee"),
    ("food", r"foods?\b|foodstuff|confection|chocolat|dairy|bak(ery|ing|eries)|meat|sausage|snack|candy|cheese|sugar|flour|mills?\b|noodle|pasta|frozen|seafood|poultry|ice cream|condiment|sauce|spice|rice\b|biscuit|cookie|cereal|canned|eggs?\b|slaughter|butcher|creamery|milk\b|yogurt|olive oil|nutrition|sweets|soy\b|tofu|salt\b|chewing gum|potato"),
    ("beauty", r"cosmetic|beauty|perfume|fragrance|skin ?care|hair ?care|hairdress|personal care|toiletr|soap|hygiene|shaving|razor"),
    ("fashion", r"fashion|clothing|clothes|apparel|footwear|shoes?\b|garment|jewell?er|jewell?ery|watch(es|maker\w*)?\b|horolog|wristwatch|clock|luxury|handbag|leather|lingerie|underwear|sportswear|haute couture|hats?\b|knitwear|jeans|uniform|menswear|womenswear|swimwear|hosiery|sneaker|athletic|luggage|suitcase"),
    ("music", r"music (?!instrument)|music\b(?!al)|record (label|company)|records\b|recording|phonograph|concert|theat(re|er)|talent agency|artist (management|agency)|event (manage|organi|promot|plann)|circus|opera\b|ballet|wrestling|performing arts|live entertainment|ticket|audio ?book|amusement|modell?ing agency|idol"),
    ("publishing", r"publish|newspaper|magazine|news\b|books?\b(?! ?(shop|store|sell|vendor|chain|retail))|press agency|press\b|comics?\b|journalism|printing (hous|compan)|print media|encyclop|type ?foundr|greeting card"),
    ("marketing", r"advertis|(?<!level )(?<!network )marketing|public relations|market research|brand(ing)? (agency|consult|design)|graphic design|(creative|design|communications?) (agency|industry|industries|studio|compan|consult|firm|services)|industrial design|media agency|seo\b|promotional|design\b|photograph|opinion poll|signage|loyalty program"),
    ("consulting", r"consult|professional services|advisory|think ?tank"),
    ("business-services", r"(private )?security\b|facility manage|facilities manage|translation|office (space|suppl|equip)|cowork|business services?|business support|certification|inspection|testing (lab|compan)|auction|trade fair|exhibition|conference|events?\b|detective|document|printing|rental|vending"),
    ("travel", r"hotel|tourism|tourist|travel|resort|hospitality|tour operator|holiday|vacation|lodging|accommodation|campsite|timeshare"),
    ("leisure", r"sports?\b|sporting\b(?! goods)|fitness|gyms?\b|(amusement|theme|water) park|leisure|recreation|casino|gambl|lotter|betting|bookmaker|golf|ski (resort|area|lift)|bowling|yacht|outdoor|football|martial arts|horse racing"),
    ("construction", r"construction|civil engineering|building (material|compan|industr|contract|suppl|product)|cement|concrete|contractor|infrastructure|roofing|glass\b|elevator|scaffold|prefabricat|dredging|home ?builder|tiles?\b|ceramic|plumbing|flooring|insulation|hvac\b|heating, ventilation|escalator|housebuild|bricks?\b(?! and mortar)"),
    ("property", r"real estate|property (develop|manage|compan|invest|servic)|housing|shopping (mall|cent)|realt(y|or)|estate agen|reit\b|landlord|real property|apartment|(business|industrial) park"),
    ("conglomerates", r"conglomerate|holding|diversified|group of companies|industrial group|zaibatsu|chaebol|keiretsu|trading (company|house)|sogo shosha|business group|concern\b"),
    ("home", r"furniture|home (applian|furnish|improve|decor|goods|product)|household|toys?\b|kitchen|mattress|bedding|lighting|lamps?\b|garden|stationery|pens?\b|cutlery|porcelain|tableware|cookware|board ?games?|tabletop|consumer goods|baby|musical instrument|piano|guitar|sporting goods|sports equipment|windows?\b|carpet|pottery|crafts?\b|gifts?\b|sewing machine|dolls?\b|model (kit|railway)|knives|umbrella|interior design|hobby|playing card|camping"),
    ("shops", r"supermarket|hypermarket|retail|department store|shops?\b|stores?\b|convenience|grocer|chain\b|wholesal|discount|booksell|bookstore|book ?(shop|store|vendor)|drugstore|pharmac(y|ies)|cash and carry|duty.free|merchandis|franchise|consumer cooperative|distribut|kiosk|flowers?\b|florist|pet (shop|store|suppl)|brick and mortar"),
    ("hardware", r"electronic|computers?\b|hardware\b|network(ing)? (equipment|hardware)|data storage|optics?\b|optical|printers?\b|displays?\b|loudspeaker|audio|hi-?fi|headphone|batter(y|ies)|instrumentation|sensors?\b|lasers?\b|measuring|calculator|3d print|television set|wearable"),
    ("chemicals", r"(agro|petro)?chemical|plastic|polymer|fertili[sz]er|paints?\b|coating|rubber|adhesive|industrial gas|dyes?\b|pigment|explosives|ink\b|detergent|resin|varnish|carbon fib"),
    ("metals", r"steel|iron\b|metal|mining|mines?\b|alumini?um|copper|gold\b|coal\b|zinc|nickel|lithium|uranium|diamond|smelt|foundry|quarry|mineral|ore\b|silver|platinum|titanium"),
    ("textiles", r"textile|cotton|wool|silk|weaving|spinning|paper|pulp|packag|cardboard|yarn|fabric|linen|carton|woven"),
    ("manufacturing", r"tobacco|cigar"),
    ("machines", r"machine|mechanical|engineering|industrial (equipment|automation|machin)|automation|pumps?\b|engines?\b|turbine|cranes?\b|tools?\b|equipment|ship ?(build|yard|construct)|boat ?(build|yard)|rolling stock|locomotive|bearing|valve|electrical (equipment|engineering|industry)|compressor|boilers?\b|hydraulic|welding|forklift|excavat|instrument"),
    ("research", r"research|laborator|scientific|science|nanotech|testing"),
    ("farming", r"agricultur|agribusiness|agro|farm|seeds?\b|livestock|fishing|fisher(y|ies)|forest|timber|wood\b|lumber|sawmill|plantation|horticultur|cattle|aquacultur|nurser(y|ies)|breeding|crops?\b"),
    ("manufacturing", r"manufactur|factory|industrial|producer|production|products?\b|makers?\b"),
)
_COMPILED = tuple((key, re.compile(rf"\b(?:{pattern})", re.IGNORECASE)) for key, pattern in _RULES)

# The same for lines and names in German, French, Dutch, Spanish, Portuguese,
# Italian, Swedish, Norwegian, Danish, Czech and Polish. Parts of words count
# here: German and its neighbours write "Fleischwarenhersteller" in one word.
_FOREIGN: tuple[tuple[str, str], ...] = (
    ("publishing", r"verlag|maison d.[ée]dition|[ée]diteur|editorial\b|editora\b|casa editrice|uitgever|f[öo]rlag|nakladatel|wydawnict|zeitung|zeitschrift|journal|krant|buchhand"),
    ("insurance", r"versicher|assuran|verzeker|seguros|seguradora|assicura|f[öo]rs[äa]kring|forsikring|poji[šs][ťt]|ubezpiecz"),
    ("banks", r"\bbank|bank\b|banque|\bbanco\b|\bbanca\b|\bbanka\b|sparkasse|sparebank|sparbank"),
    ("investing", r"beteiligungsgesellschaft|verm[öo]gensverwalt|risikokapital|capital.risque|fonds\b"),
    ("drinks", r"brauerei|brasserie|brouwerij|cervez|cervej|birrificio|bryggeri|pivovar|browar|weingut|winzer|viticole|vin[íi]cola|bodega|cantina\b|wijn|likör|destiller|brennerei"),
    ("airlines", r"fluggesellschaft|compagnie a[ée]rienne|luchtvaartmaatschappij|aerol[íi]nea|companhia a[ée]rea|compagnia aerea|flygbolag|flyselskab|flyselskap|leteck|linie lotnicze|flughafen|a[ée]roport"),
    ("shipping", r"reederei|rederij|\brederi|naviera|schiffahrt|schifffahrt"),
    ("rail-bus", r"busunternehmen|eisenbahn|verkehrsunternehmen|verkehrsbetrieb|verkehrsverbund|ferroviaire|ferrocarril|ferrovi|autobus|[ôo]nibus|busbedrijf|vervoerbedrijf|busselskap|buss?bolag|busselskab|dopravce|dopravn|przewo[źz]nik|kolej|bergbahn|seilbahn|transport.{0,12}commun"),
    ("logistics", r"spedition|logisti|transportunternehmen|transportbedrijf|transportes\b|entreprise de transport"),
    ("construction", r"bauunternehm|baugesellschaft|hochbau|tiefbau|baustoff|\bbtp\b|entreprise de construction|bouwbedrijf|constructora|construtora|costruzioni|byggf[öo]retag|entrepren[öo]r|stavebn|budowlan"),
    ("property", r"immobil|wohnungs|wohnbau|logement|habitat\b|woningcorporatie|inmobiliaria|imobili[áa]ria|fastighet|eiendom|ejendom|bostad|nieruchomo"),
    ("architecture", r"architekt|architecte|arquitect|arquitet|architett|arkitekt"),
    ("law", r"rechtsanw|anwaltskanzlei|avocats|advocaten|abogados|advogados|avvocati|advokat|wirtschaftspr[üu]f|notaire"),
    ("consulting", r"unternehmensberat|beratungsunternehm|conseil\b|adviesbureau|consultor"),
    ("hiring", r"zeitarbeit|personaldienst|int[ée]rim\b|uitzendbureau|bemannings"),
    ("it-services", r"it-dienstleist|it-beratung|systemhaus|\besn\b|services informatiques|it-konsult|it-bedrijf"),
    ("software", r"softwar|logiciel|informatique|inform[áa]tica|programvar"),
    ("games", r"computerspiel|videospiel|jeux? vid[ée]o|videojuegos|spielentwick"),
    ("telecom", r"telekom|t[ée]l[ée]com|telefon(ie|gesell|i[ck]a)|mobilfunk"),
    ("cars", r"automobil|fahrzeug|motorrad|fahrrad|constructeur auto|autofabrikant|biltillverk|bilforhandler"),
    ("aircraft", r"flugzeug|a[ée]ronauti|raumfahrt|hubschrauber|luft.{0,5}raumfahrt"),
    ("defence", r"r[üu]stung|waffen|armement|wapen"),
    ("power", r"energieversorg|stadtwerke|elektrizit|[ée]lectricit|elettric|energiebedrijf|stromversorg|elv[æe]rk|energetick|energiekonzern"),
    ("water", r"wasserversorg|entsorg|abfall|d[ée]chets|recycling|\beau\b"),
    ("oil", r"mineral[öo]l|tankstell|p[ée]trol|petr[óo]leo|erd[öo]l|erdgas"),
    ("pharma", r"pharma|farmac|arzneimittel|l[ée]k[áa]rensk"),
    ("medical", r"medizintechnik|sanit[äa]tshaus|h[öo]rger[äa]t"),
    ("care", r"krankenhaus|klinik|clinique|pflege|sant[ée]\b|ziekenhuis|sjukv[åa]rd"),
    ("food", r"lebensmittel|fleisch|wurst|b[äa]ckerei|molkerei|k[äa]serei|schokolade|agroalimentaire|alimentos|alimentar|voedsel|livsmedel|n[æe]ringsmid|potravin|spo[żz]yw|boulangerie|fromager|laitier|zuivel|mejeri|s[üu][ßs]waren|konditorei|m[üu]hle\b"),
    ("restaurants", r"systemgastronomie|restaurantkette|cha[îi]ne de restau"),
    ("travel", r"hotelkette|reiseveranst|reiseb[üu]ro|tourism|agence de voyage|viajes|viagens|reisebureau|resebolag"),
    ("fashion", r"modeunternehmen|bekleid|schuh|schmuck|juwel|uhren|v[êe]tement|mode\b|kleding|ropa\b|calzad|moda\b|horloge|bijou|kl[äa]der"),
    ("home", r"m[öo]bel|spielzeug|haushaltsger|meuble|jouet|meubel|muebles|m[óo]veis|mobili\b|leksak|leget[øo]j|orgelbau|klavier|musikinstrument|piano|orgue"),
    ("shops", r"supermarkt|supermarch|supermerca|einzelhandel|warenhaus|kaufhaus|gro[ßs]handel|handelskette|grande distribution|magasin|winkel|detailhandel|dagligvare|obchod|sie[ćc] sklep|lojas|tiendas|handelsunternehm|apotheke|drogerie"),
    ("film", r"filmprodukt|fernseh|rundfunk|h[öo]rfunk|production audiovisuelle|cin[ée]ma|t[ée]l[ée]vis|omroep|filmbolag|produktionsselskab"),
    ("music", r"plattenlabel|musiklabel|label (de musique|discographique)|platenlabel|skivbolag|plateselskap|discogr[áa]fic|gravadora|konzert|theater\b|th[ée][âa]tre"),
    ("marketing", r"werbeagentur|agence de publicit|reclamebureau|agencia de publicidad|marktforsch|reklambyr"),
    ("machines", r"maschinenbau|maschinen|werkzeug|anlagenbau|schiffswerft|\bwerft\b|chantier naval|astillero|estaleiro|cantiere navale|skeppsvarv|skipsverft|lokomotiv|machinefabriek|stroj[íi]r|mekanisk|armaturen|pumpen|motorenbau"),
    ("hardware", r"elektronik|elektrotechnik|[ée]lectronique|electr[óo]nica|elettronica|optik\b"),
    ("chemicals", r"chemie|chemisch|chimi(e|que)|qu[íi]mic|chimic|kemisk|kunststoff|lack(e|fabrik)|farben"),
    ("metals", r"stahl|metall|bergbau|bergwerk|gie[ßs]erei|h[üu]tte\b|sid[ée]rurg|m[ée]tallurg|acier|minera[çc]|miner[íi]a|staalbedrijf|gruv|hutnic"),
    ("textiles", r"textil|papier|spinnerei|weberei|verpackung|karton|filature|papel\b|tessil"),
    ("farming", r"landwirtschaft|forstbetrieb|agricol|agr[íi]col|gartenbau|s[äa]gewerk|saatgut|scierie|skogs|jordbruk|landbrug"),
    ("conglomerates", r"mischkonzern|holding"),
    ("manufacturing", r"hersteller|fabrikant|fabricant|fabbrica|f[áa]brica|tillverk|produsent|producent|v[ýy]robce"),
)
_FOREIGN_COMPILED = tuple((key, re.compile(pattern, re.IGNORECASE)) for key, pattern in _FOREIGN)
# "Technology company" is said about chip makers, web shops and consultants alike.
_VAGUE_TECH = re.compile(r"\btech(nology|nologies)?\b", re.IGNORECASE)

# Wikidata files these under "organisations with a website", but they are not
# companies somebody can work for in the usual sense, or not for a jobs site.
_NOT_A_COMPANY = re.compile(
    r"\b(communes?|municipalit\w+|(human )?settlement|city(?! gas)|town|village|county|prefecture|arrondissement|region|island|archipelago|"
    r"(territorial|overseas|administrative) \w+|province|district|territory|state of|capital of|castle|palace|monument|tunnel|bridge|dam|canal|"
    r"power (plant|station)|wind farm|railway (line|station)|(tram|bus|metro) (line|stop|station)|skyscraper|stadium|arena|cemetery|protected area|"
    r"schools?|college|universit\w*|kindergarten|academ(y|ies)|librar(y|ies)|museum|"
    r"(public institution of )?inter-?(municipal|communal|communalit)\w*|communaut[ée]|agglomeration community|unitary authority|\w+ council|combined authority|"
    r"nhs( foundation)? trust|youth organization|student (union|welfare)|(general incorporated |sports |non-?commercial |football )association|archives?|archival institution|copyright collective|"
    r"supporters' group|(auto )?racing team|youtube channel|vtuber agency|wikimedia chapter|public administration|administration publique|membership organi[sz]ations?|"
    r"local (road corporation|authority|government)|social insurance|accrediting body|aid agency|marching band|tavern|cabaret|discoth[èe]que|art gallery|congregation|social enterprise|"
    r"legislature|parliament|navy|army|air force|armed forces|police|government agency|ministry|regulator|regulatory|public authority|government of|embassy|"
    r"(international|intergovernmental) organi[sz]ation|united nations|specialized agency|political party|statutory body|department of|central bank of the|"
    r"non-?profit|not-for-profit|charit\w+|ngo|non-governmental|learned society|scientific society|(professional|trade|voluntary|industry|sports?) (association|body)|"
    r"(trade|labou?r) union|advocacy|governing body|federation|think tank|"
    r"(sports?|football|soccer|basketball|baseball|hockey|rugby|cricket|volleyball|handball|cycling|chess|golf|tennis|athletics) (club|team|league)|sports league|"
    r"church|religious|monastery|diocese|parish|orchestra|choir|symphony|festival|award|competition|championship|"
    r"onsen|public bath|nightclub|pub|hostel|mountain hut|shooting range|drive-in|stud farm|zoo|botanical|"
    r"porn\w*|adult (film|entertainment|video|industry)|sex|erotic\w*|escort|brothel|strip club|hentai|"
    r"defunct|former|dissolved|bankrupt|fictional|hoax|historical|closed|"
    r"cryptocurrenc(y|ies)|stock market index|airline alliance|open data portal|repository|standard|programming language|"
    r"research (institute|cent(re|er)|project|organi[sz]ation|group)|scientific institut\w+|observatory|laborator(y|ies) of)\b|\bbar$|^(foundation|association)$", re.IGNORECASE)
# These are things a company makes. Alone they do not make the entry a company.
_THINGS = re.compile(
    r"^(video streaming service|.*\b(website|software|mobile app|application|app store|email client|webmail|brand|trademark|newspaper|magazine|"
    r"video game|television channel|radio station|television station|channel|radio network|product|model|database|search engine|series|periodical|"
    r"imprint|service|system|platform|network|format|tool|game|operating system|blog|podcast|format|list|line|plan|program|catalog))$", re.IGNORECASE)
# Says only "this is a company", not which kind.
_PLAIN = frozenset((
    "business", "enterprise", "company", "public company", "organization", "privately held company", "private company",
    "subsidiary company", "subsidiary", "commercial organization", "corporation", "joint-stock company", "limited company",
    "kabushiki gaisha", "kōkai gaisha", "joint venture", "startup company", "startup", "multinational corporation",
    "state-owned enterprise", "public enterprise", "Chinese state-owned enterprise", "family business", "headquarters", "chain",
    "economic entity", "legal entity", "limited liability company", "société anonyme", "partnership", "cooperative",
    "corporate group", "affiliate", "small and medium-sized enterprises", "unicorn", "business division", "local Internet registry",
    "Gesellschaft mit beschränkter Haftung", "Societas Europaea", "multi-level marketing company", "identity provider",
    "International Standard Industrial Classification", "industry", "commerce", "service", "trade", "activities of head offices",
))
_COMPANY_WORD = re.compile(
    r"\b(compan(y|ies)|corporation|firm|business|enterprise|manufacturer|retailer|provider|group|developer|"
    r"publisher|bank|insurer|airline|conglomerate|producer|subsidiary|startup|agency|studio|supplier)\b", re.IGNORECASE)

ABOUT_VOTES, KIND_VOTES, INDUSTRY_VOTES, LIST_VOTES, NAME_VOTES, MAKES_VOTES, VAGUE_VOTES = 7, 5, 4, 4, 3, 1, 2
# General words lose against anything that is more exact.
# "Internet Archive" is no internet company, "Bertelsmann Holding" no conglomerate.
_NOT_BY_NAME = frozenset(("manufacturing", "internet", "conglomerates", "learning", "research", "other-finance"))
_GENERAL = {"manufacturing": 4, "conglomerates": 4, "business-services": 3, "research": 3, "other-finance": 3, "shops": 1}


@lru_cache(maxsize=60_000)
def field_in(text: str) -> str | None:
    """The field a piece of text sounds like, or None."""
    return next((key for key, pattern in _COMPILED if pattern.search(text)), None)


def says_something(text: str) -> bool:
    """Whether a line tells what a company does."""
    return field_in(text) is not None or bool(_VAGUE_TECH.search(text))


@lru_cache(maxsize=60_000)
def field_in_foreign(text: str) -> str | None:
    """The same for a text that is not in English."""
    return next((key for key, pattern in _FOREIGN_COMPILED if pattern.search(text)), None)


def is_company(kinds: Iterable[str], about: str = "", *, runs_itself: bool = False) -> bool:
    """False for towns, schools, clubs and charities, and for a website or brand alone.

    Args:
        runs_itself: it has a head office, staff or shares, so "YouTube" is more than a website.
    """
    kinds = set(kinds)
    if any(_NOT_A_COMPANY.search(kind) for kind in kinds) or _NOT_A_COMPANY.search(about):
        return False
    if kinds and all(_THINGS.search(kind) for kind in kinds):
        return runs_itself or bool(_COMPANY_WORD.search(about))
    return True


def field_of(*, kinds: Iterable[str] = (), industries: Iterable[str] = (), about: str = "",
             makes: Iterable[str] = (), name: str = "", foreign: str = "", lists: Iterable[str] = ()) -> str:
    """The field with the most votes. "other" when nothing says what the company does.

    Args:
        foreign: a line about it in another language, for companies without an English one.
        lists: the fields of the Wikipedia lists it is on.
    """
    votes: Counter[str] = Counter()
    vague = 0

    def vote(text: str, worth: int) -> str | None:
        nonlocal vague
        key = field_in(text)
        if key:
            votes[key] += worth
        elif _VAGUE_TECH.search(text):
            vague += 1
        return key

    said = vote(about, ABOUT_VOTES) if about else None
    for texts, worth in ((kinds, KIND_VOTES), (industries, INDUSTRY_VOTES), (makes, MAKES_VOTES)):
        for text in texts:
            if text not in _PLAIN:
                vote(text, worth)
    if foreign and (key := field_in_foreign(foreign) or field_in(foreign)):
        votes[key] += ABOUT_VOTES
    for key in lists:
        votes[key] += LIST_VOTES
    if name and (key := field_in(name) or field_in_foreign(name)) and key not in _NOT_BY_NAME:
        votes[key] += NAME_VOTES
    if vague:
        votes["software"] += VAGUE_VOTES
    if not votes:
        return OTHER
    if len(votes) > 1:
        for key, less in _GENERAL.items():
            if key in votes:
                votes[key] -= less
    best = max(votes.values())
    winners = [key for key, count in votes.items() if count == best]
    return said if said in winners else winners[0]
