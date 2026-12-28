#!/usr/bin/env python3
"""Deduplicate and tag contract records.

Adds country, market segment, product tags and a normalized USD-million
amount to every record in data/contracts.json.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).parent
CONTRACTS = BASE / "data" / "contracts.json"

COUNTRY_PATTERNS = [
    ("美国", r"\bU\.?S\.?A?\.?\b|United States|America|American|USCIS|DHS|DoD|Pentagon|Navy|Army|Air Force|Washington|Department of|Administration|Agency|Bureau|Commission|DISA|FAA|IRS|DARPA|\bNRO\b|\bNGA\b|SOCOM|CENTCOM|INDOPACOM|EUCOM|TRANSCOM|STRATCOM|CYBERCOM|AFRICOM|NORTHCOM|Space Force|Marine Corps|Coast Guard|Secret Service|Treasury|Homeland|Veterans Affairs|\bVA\b|State Department|Defense Department|Energy Department|Justice Department|Commerce Department|\bUSDA\b|\bFDA\b|\bHHS\b|\bNIH\b|\bCDC\b|\bICE\b"),
    ("中国", r"中国|China|Chinese|昌信|中信|华为|阿里|腾讯|百度|字节"),
    ("北约", r"\bNATO\b|North Atlantic|北约"),
    ("英国", r"\bUK\b|U\.K\.|United Kingdom|Britain|England|Scotland|Wales|NHS|Ministry of Defence|\bMOD\b"),
    ("法国", r"France|French"),
    ("德国", r"Germany|German|Bayern|Bavaria|Bundes"),
    ("意大利", r"Italy|Italian"),
    ("西班牙", r"Spain|Spanish"),
    ("荷兰", r"Netherlands|Dutch|Holland"),
    ("比利时", r"Belgium|Belgian"),
    ("波兰", r"Poland|Polish"),
    ("乌克兰", r"Ukraine|Ukrainian"),
    ("以色列", r"Israel|Israeli"),
    ("日本", r"Japan|Japanese"),
    ("韩国", r"Korea|Korean"),
    ("澳大利亚", r"Australia|Australian"),
    ("新西兰", r"New Zealand|NZ\$"),
    ("加拿大", r"Canada|Canadian"),
    ("丹麦", r"Denmark|Danish"),
    ("挪威", r"Norway|Norwegian"),
    ("瑞典", r"Sweden|Swedish"),
    ("芬兰", r"Finland|Finnish"),
    ("瑞士", r"Switzerland|Swiss"),
    ("奥地利", r"Austria|Austrian"),
    ("希腊", r"Greece|Greek"),
    ("葡萄牙", r"Portugal|Portuguese"),
    ("爱尔兰", r"Ireland|Irish"),
    ("卢森堡", r"Luxembourg"),
    ("捷克", r"Czech"),
    ("罗马尼亚", r"Romania|Romanian"),
    ("匈牙利", r"Hungary|Hungarian"),
    ("土耳其", r"Turkey|Turkish"),
    ("沙特", r"Saudi"),
    ("阿联酋", r"UAE|United Arab Emirates|Emirates"),
    ("卡塔尔", r"Qatar"),
    ("印度", r"India|Indian"),
    ("新加坡", r"Singapore"),
    ("台湾", r"Taiwan"),
    ("巴西", r"Brazil|Brazilian"),
    ("墨西哥", r"Mexico|Mexican"),
]

GOVERNMENT_RULES = [
    ("国防", r"defen[cs]e|military|army|navy|air force|armed forces|国防|军队|军事|军"),
    ("国安", r"national security|intelligence agency|intelligence community|intelligence service|\bCIA\b|\bNSA\b|\bFBI\b|\bDHS\b|homeland security|情报机构|情报部门|国家安全|国安"),
    ("军工", r"weapon|missile|arms|munitions|军工|武器|导弹"),
    ("市政", r"\bcity\b|municipal|local government|mayor|市政|城市|地方政府|州政府"),
]

ENTERPRISE_RULES = [
    ("医疗", r"hospital|\bNHS\b|healthcare|medical|pharma|clinic|医疗|医院|制药|卫生"),
    ("金融", r"bank|financial|insurance|capital|asset management|金融|银行|保险|资本"),
    ("制造", r"manufactur|automotive|industrial|factory|制造|汽车|工业"),
    ("能源", r"energy|oil|gas|petroleum|utility|power|能源|石油|天然气|电力"),
    ("零售", r"retail|e-commerce|commerce|store|零售|电商|商业"),
    ("科技", r"technology|software|internet|telecom|科技|软件|互联网|电信"),
    ("物流", r"logistics|shipping|freight|transport|物流|运输|航运"),
    ("农业", r"agricultur|farm|food|农业|食品"),
    ("教育", r"education|university|school|academic|教育|大学"),
    ("媒体", r"media|entertainment|gaming|媒体|娱乐|游戏"),
]

PRODUCT_PATTERNS = [
    ("Foundry", r"\bFoundry\b"),
    ("Gotham", r"\bGotham\b"),
    ("AIP", r"\bAIP\b|Artificial Intelligence Platform"),
    ("Apollo", r"\bApollo\b"),
    ("Maven", r"\bMaven\b"),
    ("Gaia", r"\bGaia\b"),
    ("Ontology", r"\bOntology\b"),
    ("Constellation", r"\bConstellation\b"),
    ("TITAN", r"\bTITAN\b"),
    ("Warp Speed", r"Warp Speed"),
    ("CoreS", r"\bCoreS\b|CORES"),
]

PRODUCT_CATEGORY_RULES = [
    ("框架协议", r"framework|blanket|IDIQ|indefinite|delivery order|BPA|task order|enterprise agreement|call for solutions|solicitation|框架|一揽子|任务订单"),
    ("数据治理", r"data governance|data management|ontology|data quality|master data|metadata|asset management|sovereign|数据治理|数据管理|主数据|元数据|资产管理"),
    ("软件许可", r"license|licensing|subscription|software services|enterprise software|许可|订阅|软件服务"),
    ("数据应用", r"analytics|analysis|AI\b|artificial intelligence|machine learning|data platform|simulation|training|数据平台|分析|智能|模拟|训练"),
    ("云服务", r"cloud|SaaS|hosting|云"),
]

FX_TO_USD = {"USD": 1.0, "GBP": 1.27, "EUR": 1.08, "NZD": 0.60, "AUD": 0.65, "CAD": 0.73}

COMPANY_COUNTRY = [
    ("日本", r"Fujitsu|富士通|Toyota|本田|Sony|Panasonic|NTT|SoftBank|Rakuten|Mitsubishi|Sumitomo|Hitachi|NEC|FANUC|Keyence|Denso"),
    ("韩国", r"Samsung|LG\b|Hyundai|Kia|SK\b|Naver|Kakao|Coupang|Changshin|昌信"),
    ("德国", r"SAP|Siemens|BASF|BMW|Mercedes|Volkswagen|Audi|Bosch|Deutsche Bank|Allianz|Bayern"),
    ("法国", r"Airbus|Total|BNP|Societe Generale|Orange|Sanofi|L'Oreal|LVMH|Dassault"),
    ("英国", r"BP\b|Shell|HSBC|Barclays|Lloyds|Vodafone|Unilever|AstraZeneca|Glaxo|Rolls-Royce|BAE"),
    ("荷兰", r"Nebius|ASML|Philips|\bING\b|Ahold|Heineken|Booking"),
    ("瑞士", r"Nestle|Novartis|Roche|UBS|Credit Suisse|Zurich"),
    ("瑞典", r"Ericsson|Volvo|IKEA|Spotify|H&M"),
    ("芬兰", r"Nokia|Kone|Wartsila"),
    ("加拿大", r"Shopify|RBC|TD Bank|BMO|Bell Canada"),
    ("澳大利亚", r"BHP|Rio Tinto|Commonwealth Bank|Westpac|ANZ|Telstra"),
    ("印度", r"Tata|Infosys|Wipro|Reliance|HCL|Tech Mahindra"),
    ("新加坡", r"DBS|OCBC|UOB|Singtel|Grab"),
    ("以色列", r"Check Point|CyberArk|Wix|Monday\.com|Fiverr"),
    ("美国", r"Zeta Global|Quicknode|Thinking Machines|AmeriLife|Stagwell|Knox Systems|Customers Bank|Armada|PwC|普华永道|Cisco|Acrisure|Microsoft|Google|Amazon|AWS|Oracle|IBM|Dell|HP\b|Intel|NVIDIA|Salesforce|ServiceNow|Snowflake|Databricks|Palantir USG"),
]


def infer_company_country(text: str) -> str | None:
    for country, pattern in COMPANY_COUNTRY:
        if re.search(pattern, text, re.I):
            return country
    return None


def extract_country(record: dict) -> str:
    text = " ".join([record.get("party") or "", record.get("tt") or "", record.get("t") or ""])
    for country, pattern in COUNTRY_PATTERNS:
        if re.search(pattern, text, re.I):
            return country
    # Fall back to the counterparty's home country.
    company_country = infer_company_country(text)
    if company_country:
        return company_country
    # Look for a delivery location in the description.
    description = record.get("ds") or ""
    for country, pattern in COUNTRY_PATTERNS:
        if re.search(pattern, description, re.I):
            return country
    return "美国"


def classify_market(record: dict) -> tuple[str, str]:
    text = " ".join([record.get("party") or "", record.get("tt") or "", record.get("ds") or ""])
    for label, pattern in GOVERNMENT_RULES:
        if re.search(pattern, text, re.I):
            return "政府", label
    if re.search(r"government|ministry|agency|department|bureau|administration|authority|commission|政府|部|局|委员会|署|\bFAA\b|\bIRS\b|\bDISA\b|\bDARPA\b|\bNRO\b|\bNGA\b|\bSOCOM\b|\bCENTCOM\b|\bINDOPACOM\b|\bEUCOM\b|\bUSCIS\b|\bDHS\b|\bDoD\b|\bNATO\b", text, re.I):
        return "政府", "其他政府"
    for label, pattern in ENTERPRISE_RULES:
        if re.search(pattern, text, re.I):
            return "企业", label
    return "企业", "其他企业"


def extract_products(record: dict) -> list[str]:
    text = " ".join([record.get("tt") or "", record.get("t") or "", record.get("ds") or ""])
    found = [name for name, pattern in PRODUCT_PATTERNS if re.search(pattern, text, re.I)]
    if found:
        return found
    for label, pattern in PRODUCT_CATEGORY_RULES:
        if re.search(pattern, text, re.I):
            return [label]
    return ["数据应用"]


def parse_value(raw: str) -> tuple[float | None, str]:
    """Return (amount in million USD, note)."""
    if not raw:
        return None, ""
    text = raw.strip()
    note = ""
    if re.search(r"a year|per year|annually|annual|每年|年度", text, re.I):
        note = "年度金额"

    currency = "USD"
    if re.search(r"£", text):
        currency = "GBP"
    elif re.search(r"€", text):
        currency = "EUR"
    elif re.search(r"NZ\$", text):
        currency = "NZD"
    elif re.search(r"A\$", text):
        currency = "AUD"
    elif re.search(r"CA\$", text):
        currency = "CAD"

    amounts = []
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*([kKmMbBnN]|million|billion|bn|万|亿)?", text):
        number = float(match.group(1).replace(",", ""))
        suffix = (match.group(2) or "").lower()
        if suffix in ("k",):
            number /= 1000
        elif suffix in ("m", "million", "百万"):
            pass
        elif suffix in ("b", "billion", "bn", "十亿"):
            number *= 1000
        elif suffix == "万":
            number /= 100
        elif suffix == "亿":
            number *= 100
        elif number >= 1000:
            number /= 1_000_000
        amounts.append(number)

    if not amounts:
        return None, note
    value = max(amounts)
    return round(value * FX_TO_USD[currency], 2), note


def main() -> int:
    records = json.loads(CONTRACTS.read_text(encoding="utf-8"))

    # Deduplicate by URL, keeping the first occurrence.
    seen = set()
    unique = []
    for record in records:
        url = record.get("u") or record.get("s")
        if url in seen:
            continue
        seen.add(url)
        unique.append(record)

    removed = len(records) - len(unique)

    for record in unique:
        # Rename the progress bucket to renewal.
        if record.get("kind") == "进展":
            record["kind"] = "续约"
        record["bc"] = [record["kind"]] if record.get("kind") else record.get("bc") or []

        record["country"] = extract_country(record)
        market, submarket = classify_market(record)
        record["market"] = market
        record["submarket"] = submarket
        record["products"] = extract_products(record)

        amount, note = parse_value(record.get("value") or "")
        record["amount_musd"] = amount
        record["amount_note"] = note

    CONTRACTS.write_text(json.dumps(unique, ensure_ascii=False, indent=1), encoding="utf-8")

    from collections import Counter
    print(f"records: {len(records)} -> {len(unique)} (removed {removed} duplicates)")
    print("kind:", Counter(r.get("kind") for r in unique).most_common())
    print("country:", Counter(r.get("country") for r in unique).most_common(10))
    print("market:", Counter((r.get("market"), r.get("submarket")) for r in unique).most_common(12))
    print("products:", Counter(p for r in unique for p in r.get("products", [])).most_common(10))
    print("amounts:", sum(1 for r in unique if r.get("amount_musd") is not None), "of", len(unique))
    return 0


if __name__ == "__main__":
    sys.exit(main())
