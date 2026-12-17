import ipaddress
import socket
from urllib.parse import unquote, urldefrag
import re
import requests
from bs4 import BeautifulSoup
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import urljoin, urlparse

from normalizer import normalize_persian_text, normalize_city, clean_entity_name
from models import ContactEntity, ActiveProject
from geo_filter import classify_geography, should_admit_entity, should_admit_project
from harvesters.text_parser import (
    extract_phones,
    extract_emails,
    extract_social_handles,
    detect_entity_type,
    relevant_sector,
    extract_architects,
    extract_contractors,
    is_excluded_domain,
    DATABASE_MARKETPLACE_KEYWORDS,
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

GENERIC_PAGE_TITLES = {
    'contact', 'about', 'contact us', 'about us', 'home', 'main', 'صفحه اصلی', 'درباره ما', 'تماس با ما',
    'صفحه نخست', 'وب سایت رسمی', 'وب‌سایت رسمی', 'پروژه ها', 'پروژه‌ها', 'نمونه کار'
}


class TargetedWebExtractor:
    def __init__(self, timeout: int = 10):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.timeout = timeout

    def fetch_page(self, url):
        for _ in range(5):
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.port not in (None, 80, 443):
                raise ValueError("Invalid public website URL")
            if any(not ipaddress.ip_address(addr[4][0]).is_global
                   for addr in socket.getaddrinfo(parsed.hostname, None)):
                raise ValueError("Non-public destination")
            with self.session.get(url, timeout=self.timeout, stream=True, allow_redirects=False) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers["Location"])
                    continue
                resp.raise_for_status()
                if "html" not in resp.headers.get("Content-Type", "").lower():
                    return url, None
                data = bytearray()
                for block in resp.iter_content(65536):
                    data.extend(block)
                    if len(data) >= 5_000_000:
                        break
                return url, BeautifulSoup(bytes(data), "html.parser")
        raise ValueError("Too many redirects")

    @staticmethod
    def related_links(soup, base):
        links = {}
        host = urlparse(base).hostname
        if host == "www.archdaily.com" and urlparse(base).path.rstrip("/") == "/office":
            regional = re.compile(r"\b(iran|tehran|isfahan|shiraz|dubai|emirates|baghdad|iraq|istanbul|ankara|baku|doha|kuwait|muscat|yerevan|karachi)\b", re.I)
            return list(dict.fromkeys(urljoin(base, a["href"]) for a in soup.select('a[href^="/office/"]')
                                      if regional.search(a["href"])))[:100]
        if host == "www.caoi.ir" and urlparse(base).path.endswith("/firms.html"):
            return list(dict.fromkeys(urljoin(base, a["href"]) for a in soup.select('a[href^="/en/firm/"]')))[:100]
        for a in soup.select("a[href]"):
            try:
                url = urldefrag(urljoin(base, a["href"].strip()))[0]
                parsed = urlparse(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or url == base or is_excluded_domain(url):
                    continue
                if re.search(r"\.(pdf|zip|png|jpe?g|mp4|svg|exe)$", parsed.path, re.I):
                    continue
                label = (a.get_text(" ", strip=True) + " " + a.get("title", "")).strip().lower()
                hint = unquote(parsed.path).lower() + " " + label
                if parsed.hostname != host:
                    if parsed.hostname.removeprefix("www.") in {"instagram.com", "linkedin.com", "facebook.com", "twitter.com", "x.com", "youtube.com"}:
                        continue
                    directory = host in ("www.archdaily.com", "archdaily.com", "www.caoi.ir", "caoi.ir")
                    official_site = directory and label.rstrip("/") in (url.lower().rstrip("/"), parsed.hostname)
                    if not official_site and not re.search(r"architect|contractor|engineer|official website|visit website|وب سایت|معمار|پیمانکار", label):
                        continue
                    rank = 1
                elif re.search(r"contact|تماس|اتصل|iletişim", hint):
                    rank = 0
                elif re.search(r"team|member|office|profile|architect|partner|company|about|firm|اعضا|دفتر|معمار|درباره|شرکت", hint):
                    rank = 2
                elif re.search(r"project|portfolio|next|پروژه|بعدی|مشاريع", hint):
                    rank = 3
                else:
                    continue
                links[url] = rank
            except ValueError:
                continue
        return sorted(links, key=links.get)[:15]

    def extract_from_website(self, base_url: str) -> Tuple[List[ContactEntity], List[ActiveProject], List[str]]:
        """
        Deep extract contacts and projects from a target office or contractor website.
        Discovers internal links to /contact, /about, /projects.
        """
        contacts: List[ContactEntity] = []
        projects: List[ActiveProject] = []
        discovered_urls: List[str] = []

        if is_excluded_domain(base_url):
            return [], [], []

        base_url, soup = self.fetch_page(base_url)
        if soup is None or is_excluded_domain(base_url):
            return [], [], []
        for tag in soup(["script", "style", "svg", "noscript", "iframe"]):
            tag.decompose()
        directory_fields = {}
        if urlparse(base_url).hostname in ("www.caoi.ir", "caoi.ir"):
            if urlparse(base_url).path.endswith("/firms.html"):
                return [], [], self.related_links(soup, base_url)
            article = soup.select_one(".item-page")
            if not article or "/en/firm/" not in urlparse(base_url).path:
                return [], [], []
            # Isolate each firm's details from shared directory contacts.
            if soup.title:
                article.insert(0, soup.title.extract())
            soup = article
            for heading in article.select("h4"):
                field = heading.find_next_sibling("div", class_="sppb-addon-text")
                if field:
                    directory_fields[heading.get_text(strip=True).lower()] = field.get_text(" ; ", strip=True)
        discovered_urls = self.related_links(soup, base_url)
        fields = [a["href"].split(":", 1)[1].split("?")[0] for a in soup.select('a[href^="tel:"], a[href^="mailto:"]')]
        text = " ".join([soup.get_text(" ", strip=True), *fields])
        if not text or urlparse(base_url).hostname in ("www.archdaily.com", "archdaily.com"):
            return [], [], discovered_urls
        if not relevant_sector(text + " " + urlparse(base_url).hostname):
            return [], [], discovered_urls
        geo_tier = classify_geography(text)
        city = "Isfahan" if geo_tier == "isfahan" else normalize_city(text)

        phones = extract_phones(text)
        emails = extract_emails(text)
        handles = extract_social_handles(text)
        if directory_fields:
            # Project locations, dates and dimensions are not office contact details.
            city = normalize_city(directory_fields.get("address", "").replace(";", " "))
            tel = directory_fields.get("tel", "")
            tel = re.sub(r"(?:\+98|0098)[\s-]*(?:\(0\)|0)?[\s-]*", "0", tel)
            tel = re.sub(r"[()\s.-]", "", tel)
            phones = extract_phones(tel)
            if phones and phones[0].startswith("021") and city == "Isfahan":
                city = "Tehran"
            handles = extract_social_handles(" ".join(directory_fields.values()))

        domain = urlparse(base_url).netloc
        comp_name = domain.replace("www.", "").split(".")[0].title()

        if soup.title:
            parts = re.split(r'[-–|]', soup.title.get_text(strip=True))
            names = [part.strip() for part in parts if part.strip() and part.strip().lower() not in GENERIC_PAGE_TITLES]
            if names:
                comp_name = clean_entity_name(names[0]) or comp_name

        # Exclude non-entities, encyclopedia articles, and commercial database titles
        EXCLUDED_COMP_NAMES = {'کارفرما', 'پیمانکار', 'طراح', 'دانشنامه', 'ویکی پدیا', 'ویکی‌پدیا', 'بانک اطلاعات'}
        is_bad_name = (
            comp_name in EXCLUDED_COMP_NAMES
            or any(k in comp_name for k in ['بانک اطلاعات', 'ویکی پدیا', 'ویکی‌پدیا', 'اطلاعات ساختمان'])
            or any(k in comp_name for k in DATABASE_MARKETPLACE_KEYWORDS)
        )
        if is_bad_name:
            return [], [], discovered_urls

        entity_type = detect_entity_type(text + " " + domain)
        if directory_fields:
            entity_type = "office"
        admit_contact, _ = should_admit_entity(entity_type, geo_tier, text)

        if admit_contact and (phones or emails or handles):
            contacts.append(ContactEntity(
                entity_type=entity_type,
                name=comp_name,
                role="مدیرعامل / دفتر معماری و مهندسی",
                company=comp_name,
                city=city,
                phone="; ".join(phones),
                email="; ".join(emails),
                social_handle="; ".join(handles),
                source_url=base_url,
                confidence="verified" if phones else "high",
            ))

        return contacts, projects, discovered_urls
