"""Il nome da cercare per ogni mercato: la sigla da sola non basta, monete diverse possono avere la stessa.

Ogni riga è stata controllata il 29/12/2026 confrontando il prezzo di Hyperliquid con quello di CoinGecko (crypto) o Yahoo Finance (il resto).
Chi non torna, o non si trova, resta fuori: l'app mostra la sigla e dice che il nome non è verificato. Meglio che indovinarlo.
"""
from __future__ import annotations

# sigla di Hyperliquid: (nome, pagina di CoinGecko). La k davanti (kPEPE) vuol dire che il prezzo è di mille monete
CRYPTO = {
    "0G": ("0G", "zero-gravity"), "2Z": ("DoubleZero", "doublezero"), "AAVE": ("Aave", "aave"), "ACE": ("Fusionist", "endurance"), "ADA": ("Cardano", "cardano"),
    "AERO": ("Aero", "aero"), "AIXBT": ("aixbt", "aixbt"), "ALGO": ("Algorand", "algorand"), "ALT": ("AltLayer", "altlayer"), "ANIME": ("Animecoin", "anime"),
    "APE": ("ApeCoin", "apecoin"), "APT": ("Aptos", "aptos"), "AR": ("Arweave", "arweave"), "ARB": ("Arbitrum", "arbitrum"), "ASTER": ("Aster", "aster-2"),
    "ATOM": ("Cosmos", "cosmos"), "AVAX": ("Avalanche", "avalanche-2"), "AVNT": ("Veranta", "avantis"), "AXS": ("Axie Infinity", "axie-infinity"),
    "AZTEC": ("Aztec", "aztec"), "BABY": ("Babylon", "babylon"), "BANANA": ("Banana Gun", "banana-gun"), "BCH": ("Bitcoin Cash", "bitcoin-cash"),
    "BERA": ("Berachain", "berachain-bera"), "BIGTIME": ("Big Time", "big-time"), "BIO": ("Bio Protocol", "bio-protocol"), "BLUR": ("Blur", "blur"),
    "BNB": ("BNB", "binancecoin"), "BOME": ("BOOK OF MEME", "book-of-meme"), "BRETT": ("Brett", "based-brett"), "BSV": ("Bitcoin SV", "bitcoin-cash-sv"),
    "BTC": ("Bitcoin", "bitcoin"), "CAKE": ("PancakeSwap", "pancakeswap-token"), "CASHCAT": ("Cash Cat", "cash-cat"), "CC": ("Canton", "canton-network"),
    "CELO": ("Celo", "celo"), "CFX": ("Conflux", "conflux-token"), "CHIP": ("USD.AI", "chip-2"), "COMP": ("Compound", "compound-governance-token"),
    "CRV": ("Curve", "curve-dao-token"), "DASH": ("Dash", "dash"), "DOGE": ("Dogecoin", "dogecoin"), "DOT": ("Polkadot", "polkadot"), "DYDX": ("dYdX", "dydx"),
    "DYM": ("Dymension", "dymension"), "EIGEN": ("EigenCloud (ex EigenLayer)", "eigenlayer"), "ENA": ("Ethena", "ethena"),
    "ENS": ("Ethereum Name Service", "ethereum-name-service"), "ETC": ("Ethereum Classic", "ethereum-classic"), "ETH": ("Ethereum", "ethereum"),
    "ETHFI": ("Ether.fi", "ether-fi"), "FARTCOIN": ("Fartcoin", "fartcoin"), "FET": ("Artificial Superintelligence Alliance", "fetch-ai"),
    "FIL": ("Filecoin", "filecoin"), "FOGO": ("Fogo", "fogo"), "GALA": ("GALA", "gala"), "GAS": ("Gas", "gas"), "GMT": ("GMT", "stepn"), "GMX": ("GMX", "gmx"),
    "GOAT": ("Goatseus Maximus", "goatseus-maximus"), "GRAM": ("Gram (ex Toncoin)", "the-open-network"), "GRASS": ("Grass", "grass"),
    "GRIFFAIN": ("GRIFFAIN", "griffain"), "HBAR": ("Hedera", "hedera-hashgraph"), "HEMI": ("Hemi", "hemi"), "HMSTR": ("Hamster Kombat", "hamster-kombat"),
    "HYPE": ("Hyperliquid", "hyperliquid"), "HYPER": ("Hyperlane", "hyperlane"), "ICP": ("Internet Computer", "internet-computer"), "IMX": ("Immutable", "immutable-x"),
    "INJ": ("Injective", "injective-protocol"), "IO": ("io.net", "io"), "IOTA": ("IOTA", "iota"), "JTO": ("Jito", "jito-governance-token"),
    "JUP": ("Jupiter", "jupiter-exchange-solana"), "KAITO": ("KAITO", "kaito"), "KAS": ("Kaspa", "kaspa"), "kBONK": ("Bonk", "bonk"), "kFLOKI": ("FLOKI", "floki"),
    "kLUNC": ("Terra Luna Classic", "terra-luna"), "kNEIRO": ("Neiro", "neiro-3"), "kPEPE": ("Pepe", "pepe"), "kSHIB": ("Shiba Inu", "shiba-inu"),
    "LAYER": ("Solayer", "solayer"), "LDO": ("Lido DAO", "lido-dao"), "LINEA": ("Linea", "linea"), "LINK": ("Chainlink", "chainlink"), "LIT": ("Lighter", "lighter"),
    "LTC": ("Litecoin", "litecoin"), "MANTA": ("Manta Network", "manta-network"), "ME": ("Magic Eden", "magic-eden"), "MEGA": ("MegaETH", "megaeth"),
    "MELANIA": ("Melania Meme", "melania-meme"), "MEME": ("Memecoin", "memecoin-2"), "MERL": ("Merlin Chain", "merlin-chain"), "MET": ("Meteora", "meteora"),
    "MINA": ("Mina Protocol", "mina-protocol"), "MNT": ("Mantle", "mantle"), "MON": ("Monad", "monad"), "MOODENG": ("Moo Deng", "moo-deng"),
    "MORPHO": ("Morpho", "morpho"), "MOVE": ("Movement", "movement"), "NEAR": ("NEAR Protocol", "near"), "NEO": ("NEO", "neo"), "NIL": ("Nillion", "nillion"),
    "NOT": ("Notcoin", "notcoin"), "NXPC": ("Nexpace", "nexpace"), "ONDO": ("Ondo", "ondo-finance"), "OP": ("Optimism", "optimism"), "ORDI": ("ORDI", "ordinals"),
    "PAXG": ("PAX Gold", "pax-gold"), "PENDLE": ("Pendle", "pendle"), "PENGU": ("Pudgy Penguins", "pudgy-penguins"), "PEOPLE": ("ConstitutionDAO", "constitutiondao"),
    "POL": ("Polygon", "polygon-ecosystem-token"), "POLYX": ("Polymesh", "polymesh"), "PONS": ("Pons", "pons"), "POPCAT": ("Popcat", "popcat"),
    "PROVE": ("Succinct", "succinct"), "PUMP": ("Pump.fun", "pump-fun"), "PURR": ("Purr", "purr-2"), "PYTH": ("Pyth Network", "pyth-network"),
    "RENDER": ("Render", "render-token"), "RESOLV": ("Resolv", "resolv"), "REZ": ("Renzo", "renzo"), "RSR": ("Reserve Rights", "reserve-rights-token"),
    "RUNE": ("THORChain", "thorchain"), "S": ("Sonic", "sonic-3"), "SAGA": ("Saga", "saga-2"), "SAND": ("The Sandbox", "the-sandbox"), "SEI": ("Sei", "sei-network"),
    "SKR": ("Seeker", "seeker"), "SKY": ("Sky", "sky"), "SNX": ("Synthetix", "havven"), "SOL": ("Solana", "solana"), "SOPH": ("Sophon", "sophon"),
    "SPX": ("SPX6900", "spx6900"), "STABLE": ("Stable", "stable-2"), "STBL": ("STBL", "stbl"), "STRK": ("Starknet", "starknet"), "STX": ("Stacks", "blockstack"),
    "SUI": ("Sui", "sui"), "SUPER": ("SuperVerse", "superfarm"), "SUSHI": ("Sushi", "sushi"), "SYRUP": ("Maple Finance", "syrup"), "TAO": ("Bittensor", "bittensor"),
    "TIA": ("Celestia", "celestia"), "TNSR": ("Tensor", "tensor"), "TRB": ("Tellor Tributes", "tellor"), "TRUMP": ("Official Trump", "official-trump"),
    "TRX": ("TRON", "tron"), "TURBO": ("Turbo", "turbo"), "UMA": ("UMA", "uma"), "UNI": ("Uniswap", "uniswap"), "USELESS": ("Useless Coin", "useless-3"),
    "USUAL": ("Usual", "usual"), "VIRTUAL": ("Virtuals Protocol", "virtual-protocol"), "VVV": ("Venice Token", "venice-token"), "W": ("Wormhole", "wormhole"),
    "WCT": ("WalletConnect Token", "connect-token-wct"), "WIF": ("dogwifhat", "dogwifcoin"), "WLD": ("Worldcoin", "worldcoin-wld"),
    "WLFI": ("World Liberty Financial", "world-liberty-financial"), "XAI": ("Xai", "xai-blockchain"), "XLM": ("Stellar", "stellar"), "XMR": ("Monero", "monero"),
    "XPL": ("Plasma", "plasma"), "XRP": ("XRP", "ripple"), "XTEN": ("Extended", "extended-2"), "YGG": ("Yield Guild Games", "yield-guild-games"),
    "ZEC": ("Zcash", "zcash"), "ZEN": ("Horizen", "zencash"), "ZETA": ("ZetaChain", "zetachain"), "ZK": ("ZKsync", "zksync"), "ZORA": ("Zora", "zora"),
    "ZRO": ("LayerZero", "layerzero"),
}
# sigla sui mercati di azioni, indici, materie prime e valute: (nome, cos'è, sigla su Yahoo Finance). Qui STX è Seagate, fra le crypto è Stacks
OTHER = {
    "TSLA": ("Tesla", "azione", "TSLA"), "NVDA": ("Nvidia", "azione", "NVDA"), "HOOD": ("Robinhood", "azione", "HOOD"), "INTC": ("Intel", "azione", "INTC"),
    "PLTR": ("Palantir", "azione", "PLTR"), "COIN": ("Coinbase", "azione", "COIN"), "META": ("Meta", "azione", "META"), "AAPL": ("Apple", "azione", "AAPL"),
    "MSFT": ("Microsoft", "azione", "MSFT"), "ORCL": ("Oracle", "azione", "ORCL"), "GOOGL": ("Alphabet (Google)", "azione", "GOOGL"),
    "AMZN": ("Amazon", "azione", "AMZN"), "AMD": ("AMD", "azione", "AMD"), "MU": ("Micron", "azione", "MU"), "SNDK": ("SanDisk", "azione", "SNDK"),
    "MSTR": ("Strategy (ex MicroStrategy)", "azione", "MSTR"), "CRCL": ("Circle", "azione", "CRCL"), "NFLX": ("Netflix", "azione", "NFLX"),
    "COST": ("Costco", "azione", "COST"), "LLY": ("Eli Lilly", "azione", "LLY"), "TSM": ("TSMC", "azione", "TSM"), "RIVN": ("Rivian", "azione", "RIVN"),
    "BABA": ("Alibaba", "azione", "BABA"), "USAR": ("USA Rare Earth", "azione", "USAR"), "CRWV": ("CoreWeave", "azione", "CRWV"), "GME": ("GameStop", "azione", "GME"),
    "HIMS": ("Hims & Hers", "azione", "HIMS"), "DKNG": ("DraftKings", "azione", "DKNG"), "LITE": ("Lumentum", "azione", "LITE"), "BX": ("Blackstone", "azione", "BX"),
    "MRVL": ("Marvell", "azione", "MRVL"), "RKLB": ("Rocket Lab", "azione", "RKLB"), "BIRD": ("Smartbird", "azione", "BIRD"), "CBRS": ("Cerebras", "azione", "CBRS"),
    "ZM": ("Zoom", "azione", "ZM"), "EBAY": ("eBay", "azione", "EBAY"), "ARM": ("Arm", "azione", "ARM"), "SPCX": ("SpaceX", "azione", "SPCX"),
    "ASML": ("ASML", "azione", "ASML"), "BB": ("BlackBerry", "azione", "BB"), "QNT": ("Quantinuum", "azione", "QNT"), "DELL": ("Dell", "azione", "DELL"),
    "IBM": ("IBM", "azione", "IBM"), "AVGO": ("Broadcom", "azione", "AVGO"), "NOW": ("ServiceNow", "azione", "NOW"), "NBIS": ("Nebius", "azione", "NBIS"),
    "WDC": ("Western Digital", "azione", "WDC"), "NOK": ("Nokia", "azione", "NOK"), "BE": ("Bloom Energy", "azione", "BE"), "QCOM": ("Qualcomm", "azione", "QCOM"),
    "STRC": ("Strategy, azione privilegiata", "azione", "STRC"), "BOT": ("Robostrategy", "azione", "BOT"), "AMAT": ("Applied Materials", "azione", "AMAT"),
    "SHAZ": ("SharonAI", "azione", "SHAZ"), "SKHY": ("SK Hynix, quotata a New York", "azione", "SKHY"), "GEV": ("GE Vernova", "azione", "GEV"),
    "IREN": ("IREN", "azione", "IREN"), "NET": ("Cloudflare", "azione", "NET"), "CRWD": ("CrowdStrike", "azione", "CRWD"), "RDDT": ("Reddit", "azione", "RDDT"),
    "AAOI": ("Applied Optoelectronics", "azione", "AAOI"), "MRNA": ("Moderna", "azione", "MRNA"), "BMNR": ("Bitmine", "azione", "BMNR"),
    "CVX": ("Chevron", "azione", "CVX"), "LRCX": ("Lam Research", "azione", "LRCX"), "UMC": ("United Microelectronics", "azione", "UMC"),
    "TWST": ("Twist Bioscience", "azione", "TWST"), "GLW": ("Corning", "azione", "GLW"), "ACN": ("Accenture", "azione", "ACN"), "TTWO": ("Take-Two", "azione", "TTWO"),
    "ANT": ("Anthropic", "azione", "ANT"), "ANTH": ("Anthropic", "azione", "ANT"), "NU": ("Nu Holdings (Nubank)", "azione", "NU"), "ICE": ("Intercontinental Exchange", "azione", "ICE"),
    "MELI": ("MercadoLibre", "azione", "MELI"), "STX": ("Seagate", "azione", "STX"), "PANW": ("Palo Alto Networks", "azione", "PANW"),
    "SNOW": ("Snowflake", "azione", "SNOW"), "SMCI": ("Super Micro Computer", "azione", "SMCI"), "RBLX": ("Roblox", "azione", "RBLX"),
    "WULF": ("TeraWulf", "azione", "WULF"), "COHR": ("Coherent", "azione", "COHR"), "APP": ("AppLovin", "azione", "APP"), "U": ("Unity", "azione", "U"),
    "SKHX": ("SK Hynix", "azione", "000660.KS"), "SMSN": ("Samsung Electronics", "azione", "005930.KS"), "HYUNDAI": ("Hyundai Motor", "azione", "005380.KS"),
    "KIOXIA": ("Kioxia", "azione", "285A.T"), "SOFTBANK": ("SoftBank", "azione", "9984.T"), "IBIDEN": ("Ibiden", "azione", "4062.T"),
    "ADVANTEST": ("Advantest", "azione", "6857.T"), "TENCENT": ("Tencent", "azione", "0700.HK"), "MINIMAX": ("MiniMax", "azione", "0100.HK"),
    "ZHIPU": ("Z.AI (Zhipu)", "azione", "2513.HK"), "UNITREE": ("Unitree (Yushu Technology)", "azione", "688836.SS"), "CAMBRICON": ("Cambricon", "azione", "688256.SS"),
    "CXMT": ("CXMT", "azione", "688825.SS"), "AMEC": ("AMEC", "azione", "688012.SS"), "GIGADEV": ("GigaDevice", "azione", "603986.SS"),
    "RELIANCE": ("Reliance Industries", "azione", "RELIANCE.NS"), "URNM": ("Sprott Uranium Miners", "etf", "URNM"), "EWY": ("iShares MSCI South Korea", "etf", "EWY"),
    "EWJ": ("iShares MSCI Japan", "etf", "EWJ"), "EWZ": ("iShares MSCI Brazil", "etf", "EWZ"), "EWT": ("iShares MSCI Taiwan", "etf", "EWT"),
    "XLE": ("Energy Select Sector SPDR", "etf", "XLE"), "DRAM": ("Roundhill Memory", "etf", "DRAM"), "SMH": ("VanEck Semiconductor", "etf", "SMH"),
    "KSTR": ("KraneShares STAR 50", "etf", "KSTR"), "KORU": ("Direxion South Korea Bull 3X", "etf", "KORU"), "LYTE": ("Roundhill Photonics & Optics", "etf", "LYTE"),
    "NCLD": ("Roundhill Neocloud", "etf", "NCLD"), "SOXL": ("Direxion Semiconductor Bull 3X", "etf", "SOXL"), "SOXS": ("Direxion Semiconductor Bear 3X", "etf", "SOXS"),
    "MAGS": ("Roundhill Magnificent Seven", "etf", "MAGS"), "XBI": ("SPDR S&P Biotech", "etf", "XBI"), "SNXX": ("Tradr 2X Long SNDK", "etf", "SNXX"),
    "TLT": ("iShares 20+ Year Treasury Bond", "etf", "TLT"), "MUU": ("Direxion MU Bull 2X", "etf", "MUU"), "TQQQ": ("ProShares UltraPro QQQ", "etf", "TQQQ"),
    "KRE": ("SPDR S&P Regional Banking", "etf", "KRE"), "SP500": ("S&P 500", "indice", "^GSPC"), "XYZ100": ("Nasdaq 100", "indice", "^NDX"),
    "KR200": ("KOSPI 200", "indice", "^KS200"), "JP225": ("Nikkei 225", "indice", "^N225"), "NIFTY": ("Nifty 50", "indice", "^NSEI"), "GOLD": ("Oro", "materia", "GC=F"),
    "SILVER": ("Argento", "materia", "SI=F"), "COPPER": ("Rame", "materia", "HG=F"), "NATGAS": ("Gas naturale", "materia", "NG=F"),
    "PLATINUM": ("Platino", "materia", "PL=F"), "PALLADIUM": ("Palladio", "materia", "PA=F"), "CL": ("Petrolio WTI", "materia", "CL=F"),
    "BRENTOIL": ("Petrolio Brent", "materia", "BZ=F"), "HO": ("Gasolio da riscaldamento", "materia", "HO=F"), "EUR": ("Euro / dollaro", "valuta", "EURUSD=X"),
    "GBP": ("Sterlina / dollaro", "valuta", "GBPUSD=X"), "JPY": ("Dollaro / yen", "valuta", "JPY=X"),
}


def ticker(coin: str) -> str:
    """La sigla con cui la conoscono tutti: `kPEPE` è PEPE."""
    return coin[1:] if coin[0] == "k" and coin[1:].isupper() else coin


def table() -> dict[str, list[str]]:
    """{chiave: [nome, sigla, cos'è, pagina]} per l'app. I mercati che non sono crypto hanno i due punti davanti: `:NVDA`."""
    out = {k: [n, ticker(k), "crypto", page] for k, (n, page) in CRYPTO.items()}
    return out | {f":{k}": [n, page.split(".")[0] if kind in ("azione", "etf") else "", kind, page] for k, (n, kind, page) in OTHER.items()}


MARKETS = table()


def find(iid: str) -> list[str] | None:
    """La riga di uno strumento: `BTC-USD-PERP.HYPERLIQUID`, `xyz:NVDA-USD-PERP.HYPERLIQUID`, `NVDA.ALPACA`."""
    s, _, venue = iid.rpartition(".")
    if venue == "ALPACA":
        return MARKETS.get(f":{s}")
    dex, sep, coin = s.split("-USD-PERP")[0].rpartition(":")
    return MARKETS.get(sep + coin) if venue == "HYPERLIQUID" else None


def full(name: str, tick: str) -> str:
    return name if not tick or tick == name else f"{name} ({tick})"
