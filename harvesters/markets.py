"""Rotate markets within each sector so short cycles also reach international firms."""
MARKETS = {
    "Dubai": ["دبی", "دبي", "دوبی"], "Abu Dhabi": ["أبوظبي", "ابوظبی"],
    "Baghdad": ["بغداد"], "Erbil": ["اربيل", "اربیل", "أربيل"],
    "Basra": ["البصرة", "بصره"], "Muscat": ["مسقط"], "Doha": ["الدوحة", "دوحه"],
    "Kuwait City": ["الكويت", "کویت"], "Baku": ["باکو", "Bakı"],
    "Yerevan": ["ایروان"], "Istanbul": ["استانبول"], "Ankara": ["آنکارا"],
    "Ashgabat": ["عشق آباد"], "Karachi": ["کراچی"], "Lahore": ["لاهور"],
    "Kabul": ["کابل"], "Herat": ["هرات"], "Sharjah": ["شارجه", "الشارقة"],
}
IRAN = "اصفهان تهران شیراز مشهد تبریز یزد کرج رشت قزوین کرمان اهواز کیش قم اراک ساری همدان بوشهر گرگان کرمانشاه اردبیل زنجان بندرعباس".split()
SECTORS = [
    ("office", "دفتر معماری", "architecture design studio"),
    ("contractor", "پیمانکار نمای شیشه ای", "curtain wall contractor"),
    ("office", "مهندسین مشاور عمران", "civil engineering consultancy"),
    ("contractor", "انبوه ساز مسکن", "real estate developer"),
    ("office", "طراحی داخلی و بازسازی", "interior design fit out"),
    ("contractor", "تولید درب و پنجره آلومینیوم", "aluminium glazing fabricator"),
    ("contractor", "پیمانکار ساخت هتل", "hotel construction contractor"),
    ("office", "مشاور انرژی ساختمان", "building envelope consultants"),
    ("contractor", "شرکت ساخت بیمارستان", "hospital construction company"),
]


def expanded_queries():
    for i, city in enumerate(IRAN):
        for j, (category, local, abroad) in enumerate(SECTORS):
            market = list(MARKETS)[(i + 5*j) % len(MARKETS)]
            yield dict(type="search_web", category=category, q=f"{local} {city} تماس با ما")
            if i < len(MARKETS):
                yield dict(type="search_web", category=category, q=f"{abroad} {market} contact email")
            if j in (0, 2):
                degree = "معماری" if j == 0 else "مهندسی عمران"
                yield dict(type="linkedin", category="individual",
                           q=f'site:linkedin.com/in/ "فارغ التحصیل" "{degree}" {city}')
                if i < len(MARKETS):
                    role = "graduate architect" if j == 0 else "junior civil engineer"
                    yield dict(type="linkedin", category="individual",
                               q=f'site:linkedin.com/in/ "{role}" {market}')
        yield dict(type="search_project", category="project", q=f"پروژه در حال ساخت برج کارفرما {city}")
    for city in ("بغداد", "أربيل", "البصرة", "دبي", "الدوحة", "مسقط", "الكويت"):
        for role in ("مكتب هندسي", "شركة مقاولات", "واجهات زجاجية"):
            yield dict(type="search_web", category="office" if role == "مكتب هندسي" else "contractor",
                       q=f"{role} {city} اتصل بنا")
