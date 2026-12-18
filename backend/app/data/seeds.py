"""Univers d'amorçage : uniquement des symboles, jamais de prix.

Devises, matières premières et indices forment des listes finies. Pour les actions et ETF, ces symboles servent
de point de départ si les screeners Yahoo sont momentanément bloqués ; la découverte automatique les complète.
"""

FOREX = {
    "EURUSD=X": ("Euro / Dollar américain", "USD"), "GBPUSD=X": ("Livre sterling / Dollar américain", "USD"),
    "USDJPY=X": ("Dollar américain / Yen", "JPY"), "USDCHF=X": ("Dollar américain / Franc suisse", "CHF"),
    "AUDUSD=X": ("Dollar australien / Dollar américain", "USD"), "USDCAD=X": ("Dollar américain / Dollar canadien", "CAD"),
    "NZDUSD=X": ("Dollar néo-zélandais / Dollar américain", "USD"), "EURGBP=X": ("Euro / Livre sterling", "GBP"),
    "EURJPY=X": ("Euro / Yen", "JPY"), "EURCHF=X": ("Euro / Franc suisse", "CHF"),
    "GBPJPY=X": ("Livre sterling / Yen", "JPY"), "EURSEK=X": ("Euro / Couronne suédoise", "SEK"),
}
COMMODITIES = {
    "GC=F": "Or", "SI=F": "Argent", "HG=F": "Cuivre", "PL=F": "Platine", "PA=F": "Palladium",
    "CL=F": "Pétrole WTI", "BZ=F": "Pétrole Brent", "NG=F": "Gaz naturel", "HO=F": "Fioul", "RB=F": "Essence",
    "ZC=F": "Maïs", "ZW=F": "Blé", "ZS=F": "Soja", "KC=F": "Café", "CC=F": "Cacao", "SB=F": "Sucre", "CT=F": "Coton",
}
INDICES = {
    "^GSPC": ("S&P 500", "USD"), "^IXIC": ("Nasdaq Composite", "USD"), "^DJI": ("Dow Jones", "USD"),
    "^RUT": ("Russell 2000", "USD"), "^VIX": ("VIX, volatilité du S&P 500", "USD"), "^FCHI": ("CAC 40", "EUR"),
    "^GDAXI": ("DAX", "EUR"), "^STOXX50E": ("Euro Stoxx 50", "EUR"), "^FTSE": ("FTSE 100", "GBP"),
    "^IBEX": ("IBEX 35", "EUR"), "FTSEMIB.MI": ("FTSE MIB", "EUR"), "^SSMI": ("SMI", "CHF"), "^AEX": ("AEX", "EUR"),
    "^N225": ("Nikkei 225", "JPY"), "^HSI": ("Hang Seng", "HKD"), "^AXJO": ("ASX 200", "AUD"), "^BSESN": ("BSE Sensex", "INR"),
}
STOCKS = {
    "AAPL": ("Apple", "USD"), "MSFT": ("Microsoft", "USD"), "NVDA": ("NVIDIA", "USD"), "AMZN": ("Amazon", "USD"),
    "GOOGL": ("Alphabet", "USD"), "META": ("Meta Platforms", "USD"), "TSLA": ("Tesla", "USD"), "JPM": ("JPMorgan Chase", "USD"),
    "MC.PA": ("LVMH", "EUR"), "TTE.PA": ("TotalEnergies", "EUR"), "AIR.PA": ("Airbus", "EUR"), "SAN.PA": ("Sanofi", "EUR"),
    "SU.PA": ("Schneider Electric", "EUR"), "SAP.DE": ("SAP", "EUR"), "SIE.DE": ("Siemens", "EUR"), "ASML.AS": ("ASML", "EUR"),
    "NESN.SW": ("Nestlé", "CHF"), "NOVN.SW": ("Novartis", "CHF"), "SHEL.L": ("Shell", "GBp"), "AZN.L": ("AstraZeneca", "GBp"),
    "7203.T": ("Toyota", "JPY"), "6758.T": ("Sony", "JPY"), "0700.HK": ("Tencent", "HKD"), "005930.KS": ("Samsung Electronics", "KRW"),
}
# Bourses du monde : avec Tokyo la nuit, l'Europe le matin et New York l'après-midi, un marché est presque toujours ouvert.
STOCKS |= {
    # CAC 40 (Euronext Paris, 9 h à 17 h 30, heure de Paris)
    "AC.PA": ("Accor", "EUR"), "AI.PA": ("Air Liquide", "EUR"), "MT.AS": ("ArcelorMittal", "EUR"), "CS.PA": ("AXA", "EUR"), "BNP.PA": ("BNP Paribas", "EUR"),
    "EN.PA": ("Bouygues", "EUR"), "CAP.PA": ("Capgemini", "EUR"), "CA.PA": ("Carrefour", "EUR"), "ACA.PA": ("Crédit Agricole", "EUR"), "BN.PA": ("Danone", "EUR"),
    "DSY.PA": ("Dassault Systèmes", "EUR"), "EDEN.PA": ("Edenred", "EUR"), "ENGI.PA": ("Engie", "EUR"), "EL.PA": ("EssilorLuxottica", "EUR"), "ERF.PA": ("Eurofins Scientific", "EUR"),
    "RMS.PA": ("Hermès", "EUR"), "KER.PA": ("Kering", "EUR"), "OR.PA": ("L'Oréal", "EUR"), "LR.PA": ("Legrand", "EUR"), "ML.PA": ("Michelin", "EUR"),
    "ORA.PA": ("Orange", "EUR"), "RI.PA": ("Pernod Ricard", "EUR"), "PUB.PA": ("Publicis", "EUR"), "RNO.PA": ("Renault", "EUR"), "SAF.PA": ("Safran", "EUR"),
    "SGO.PA": ("Saint-Gobain", "EUR"), "GLE.PA": ("Société Générale", "EUR"), "STLAP.PA": ("Stellantis", "EUR"), "STMPA.PA": ("STMicroelectronics", "EUR"),
    "TEP.PA": ("Teleperformance", "EUR"), "HO.PA": ("Thales", "EUR"), "URW.PA": ("Unibail-Rodamco-Westfield", "EUR"), "VIE.PA": ("Veolia", "EUR"),
    "DG.PA": ("Vinci", "EUR"), "VIV.PA": ("Vivendi", "EUR"),
    # Autres grandes valeurs européennes
    "ALV.DE": ("Allianz", "EUR"), "BAS.DE": ("BASF", "EUR"), "BAYN.DE": ("Bayer", "EUR"), "BMW.DE": ("BMW", "EUR"), "DTE.DE": ("Deutsche Telekom", "EUR"),
    "MBG.DE": ("Mercedes-Benz", "EUR"), "RHM.DE": ("Rheinmetall", "EUR"), "IFX.DE": ("Infineon", "EUR"), "ADS.DE": ("Adidas", "EUR"), "VOW3.DE": ("Volkswagen", "EUR"),
    "ADYEN.AS": ("Adyen", "EUR"), "INGA.AS": ("ING", "EUR"), "SAN.MC": ("Banco Santander", "EUR"), "ITX.MC": ("Inditex", "EUR"), "IBE.MC": ("Iberdrola", "EUR"),
    "ENEL.MI": ("Enel", "EUR"), "RACE.MI": ("Ferrari", "EUR"), "ROG.SW": ("Roche", "CHF"), "UBSG.SW": ("UBS", "CHF"),
    "HSBA.L": ("HSBC", "GBp"), "ULVR.L": ("Unilever", "GBp"), "BP.L": ("BP", "GBp"), "RR.L": ("Rolls-Royce", "GBp"),
    # Asie et Océanie (la nuit, heure de Paris)
    "9984.T": ("SoftBank Group", "JPY"), "6861.T": ("Keyence", "JPY"), "8306.T": ("Mitsubishi UFJ", "JPY"), "6501.T": ("Hitachi", "JPY"), "7974.T": ("Nintendo", "JPY"),
    "9988.HK": ("Alibaba", "HKD"), "1299.HK": ("AIA Group", "HKD"), "2330.TW": ("TSMC", "TWD"), "BHP.AX": ("BHP", "AUD"), "CBA.AX": ("Commonwealth Bank", "AUD"),
    "RELIANCE.NS": ("Reliance Industries", "INR"),
}

ETFS = {
    "SPY": ("SPDR S&P 500", "USD"), "QQQ": ("Invesco QQQ (Nasdaq 100)", "USD"), "VT": ("Vanguard Total World", "USD"),
    "IWM": ("iShares Russell 2000", "USD"), "EEM": ("iShares MSCI Emerging Markets", "USD"), "TLT": ("iShares 20+ Year Treasury", "USD"),
    "GLD": ("SPDR Gold Shares", "USD"), "XLE": ("Energy Select Sector", "USD"), "XLK": ("Technology Select Sector", "USD"),
    "IWDA.AS": ("iShares Core MSCI World", "EUR"), "CW8.PA": ("Amundi MSCI World", "EUR"), "VUSA.AS": ("Vanguard S&P 500", "EUR"),
}
CRYPTO = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT",
          "DOTUSDT", "LTCUSDT", "TRXUSDT"]
