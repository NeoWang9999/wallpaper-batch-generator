# -*- coding: utf-8 -*-
"""八字 / 五行 / 星座 计算辅助。

输入公历 datetime -> 输出结构化命理事实，供 AI prompt 使用。
五行分布自行从八字四柱（4 天干 + 4 地支 = 8 字）映射统计。
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

import cnlunar


# 天干 -> 五行
_STEM_WUXING: dict[str, str] = {
    "甲": "木", "乙": "木",
    "丙": "火", "丁": "火",
    "戊": "土", "己": "土",
    "庚": "金", "辛": "金",
    "壬": "水", "癸": "水",
}

# 地支 -> 主气五行（仅取本气，简化）
_BRANCH_WUXING: dict[str, str] = {
    "子": "水", "丑": "土",
    "寅": "木", "卯": "木",
    "辰": "土", "巳": "火",
    "午": "火", "未": "土",
    "申": "金", "酉": "金",
    "戌": "土", "亥": "水",
}


@dataclass
class BaziFacts:
    """命理事实对象，可直接序列化为 dict 喂给 AI。"""
    year_pillar: str       # 年柱，如 "乙亥"
    month_pillar: str      # 月柱
    day_pillar: str        # 日柱
    hour_pillar: str       # 时柱
    bazi_pretty: str       # "乙亥 / 己丑 / 甲子 / 甲子"
    wuxing_count: dict[str, int]    # {"木":2, "火":0, "土":2, "金":0, "水":4}
    wuxing_pretty: str     # "木 2  火 0  土 2  金 0  水 4"
    wuxing_strong: list[str]   # 较旺的元素，如 ["水"]
    wuxing_weak: list[str]     # 较弱/缺的元素，如 ["火","金"]
    wuxing_feature: str    # 一句话特征，如 "水旺、火金偏弱"
    star_zodiac: str       # "水瓶座"
    chinese_zodiac: str    # 生肖："猪"
    lunar_pretty: str      # "一九九五 腊月大 初八"

    def to_dict(self) -> dict:
        return {
            "bazi": self.bazi_pretty,
            "year_pillar": self.year_pillar,
            "month_pillar": self.month_pillar,
            "day_pillar": self.day_pillar,
            "hour_pillar": self.hour_pillar,
            "wuxing_pretty": self.wuxing_pretty,
            "wuxing_strong": "、".join(self.wuxing_strong) or "无明显偏旺",
            "wuxing_weak": "、".join(self.wuxing_weak) or "无明显偏弱",
            "wuxing_feature": self.wuxing_feature,
            "star_zodiac": self.star_zodiac,
            "chinese_zodiac": self.chinese_zodiac,
            "lunar": self.lunar_pretty,
        }


def _count_wuxing(*pillars: str) -> dict[str, int]:
    """每柱 2 字（天干+地支），统计五行频次。"""
    count = {"木": 0, "火": 0, "土": 0, "金": 0, "水": 0}
    for pillar in pillars:
        if len(pillar) < 2:
            continue
        stem, branch = pillar[0], pillar[1]
        if stem in _STEM_WUXING:
            count[_STEM_WUXING[stem]] += 1
        if branch in _BRANCH_WUXING:
            count[_BRANCH_WUXING[branch]] += 1
    return count


def _wuxing_feature_line(count: dict[str, int]) -> tuple[list[str], list[str], str]:
    """从五行计数得出偏旺/偏弱列表与一句话特征。

    简化口径：
      - 总数 8。平均 1.6。
      - >=3 视为偏旺；==0 视为缺；==1 视为偏弱
      - 同分则全部并列
    """
    strong = [k for k, v in count.items() if v >= 3]
    weak = [k for k, v in count.items() if v == 0]
    if not weak:
        weak = [k for k, v in count.items() if v == 1]

    parts = []
    if strong:
        parts.append("、".join(strong) + "偏旺")
    if weak:
        # 区分缺与弱（缺 = 0，弱 = 1）
        missing = [k for k, v in count.items() if v == 0]
        light = [k for k, v in count.items() if v == 1]
        if missing:
            parts.append("、".join(missing) + "缺")
        if light and not missing:
            parts.append("、".join(light) + "偏弱")
        elif light:
            parts.append("、".join(light) + "偏弱")
    feature = "；".join(parts) if parts else "五行较为均衡"
    return strong, weak, feature


def compute_bazi(dt: datetime.datetime) -> BaziFacts:
    """公历 datetime -> BaziFacts。"""
    a = cnlunar.Lunar(dt, godType="8char")
    year_p = a.year8Char
    month_p = a.month8Char
    day_p = a.day8Char
    hour_p = a.twohour8Char

    count = _count_wuxing(year_p, month_p, day_p, hour_p)
    wuxing_pretty = "  ".join(f"{k} {v}" for k, v in count.items())
    strong, weak, feature = _wuxing_feature_line(count)

    return BaziFacts(
        year_pillar=year_p,
        month_pillar=month_p,
        day_pillar=day_p,
        hour_pillar=hour_p,
        bazi_pretty=f"{year_p} / {month_p} / {day_p} / {hour_p}",
        wuxing_count=count,
        wuxing_pretty=wuxing_pretty,
        wuxing_strong=strong,
        wuxing_weak=weak,
        wuxing_feature=feature,
        star_zodiac=str(a.starZodiac),
        chinese_zodiac=str(a.chineseYearZodiac),
        lunar_pretty=f"{a.lunarYearCn} {a.lunarMonthCn} {a.lunarDayCn}",
    )


# ---------------------------------------------------------------------------
# 公历输入解析
# ---------------------------------------------------------------------------

# 接受的格式：
#   1996-01-27 23:30
#   1996/01/27 23:30
#   1996-01-27 (无时间，按当日 12:00)
#   datetime 对象（YAML 自动解析的 ISO）
_DATETIME_PATTERNS = [
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d",
    "%Y/%m/%d",
]


def parse_solar_input(value) -> datetime.datetime | None:
    """把 YAML 里的 公历 字段解析成 datetime。失败返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day, 12, 0)
    s = str(value).strip()
    for fmt in _DATETIME_PATTERNS:
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            continue
    # 兜底：抓 YYYY MM DD HH MM
    m = re.match(
        r"^(\d{4})\D+(\d{1,2})\D+(\d{1,2})(?:\D+(\d{1,2})\D+(\d{1,2}))?",
        s,
    )
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        h = int(m[4]) if m[4] else 12
        mi = int(m[5]) if m[5] else 0
        try:
            return datetime.datetime(y, mo, d, h, mi)
        except ValueError:
            return None
    return None
