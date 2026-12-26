"""从 BIRD 业务库和官方字段说明，生成给大模型看的字段说明。

用法（先按 README 第 6 步下载业务库）：
    python -m scripts.build_column_notes

生成两个文件，都在 data/bird/ 下：
    column_notes.json         每一列的说明、取值含义、示例值和提示，选完表后补进提示词
    column_notes_issues.csv   台账，每处改动和每个数据问题的依据

约定
- 原始文件只读打开，数据库里的值一个都不改。
- 说明只来自官方 CSV 和数据库本身，不读题目、evidence、参考 SQL。
- 人工改动全部写在下面的 RULES 里，每条带依据。带 sql 的条目每次都重新查一遍，
  数字现算；ok 判定不成立就中止，避免数据变了而提示还是旧的。
- 相同输入重跑，两个输出文件逐字节相同。

--drop-contested：不写"官方说明与数据矛盾、待用户裁定"的那几条，退回官方原文。
"""
import argparse
import collections
import concurrent.futures as cf
import csv
import hashlib
import io
import json
import pathlib
import re
import sqlite3
import sys
import time

DESC_MAX, VAL_MAX, EX_MAX, NOTE_MAX, FEW = 200, 300, 60, 120, 12
DB_SECONDS = 55  # 单库时限，超了就报错，不产出半截结果

# ---------------------------------------------------------------- 文字清洗

C1 = {i: (bytes([i]).decode("cp1252", "ignore") or " ") for i in range(0x80, 0xA0)}
MARK = re.compile(r"^\s*common\s*sense\s+(evidence|reasoning)\s*:?\s*", re.I)
USELESS = re.compile(r"^(not|un)[\s-]*(quite\s+)?useful\.?$", re.I)
QUOTED_LIST = re.compile(r'^"[^"]+"(, "[^"]+")+$')
LEAD_IN = re.compile(r"^(The field is coded as follows|Values are as follows|Definitions of the valid status types are listed below): ")
FORMAT_ONLY = re.compile(r"^(e\.g\. [\dYMD]{4}-[\dYMD]{2}-[\dYMD]{2}\S*( 00:00:00)?|in the form YYMMDD)(; )?")


def squash(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def base(s):
    s = s.translate(C1).replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\xa0", " ").replace("\ufffd", "•").replace("\t", " ")
    s = s.replace("：", ": ").replace("，", ", ").replace("\\'", "'")
    return re.sub(r"\s*\(opens new window\)", "", s)


def one_line(s):
    s = re.sub(r"\s+", " ", base(s)).strip()
    return re.sub(r"\s+([,.;:])(?=\s|$)", r"\1", s).rstrip(" ,;:")


def many_lines(s):
    out = ""
    for ln in base(s).split("\n"):
        ln = MARK.sub("", re.sub(r"^\s*[•·]\s*", "", ln))
        ln = re.sub(r"\s+", " ", re.sub(r"^\s*[•·]\s*", "", ln)).strip().rstrip(";").strip()
        if ln:
            sentence_end = out.endswith(":") or (out.endswith(".") and not out.endswith(".."))
            out += ("" if not out else " " if sentence_end else "; ") + ln
    out = LEAD_IN.sub("", re.sub(r'"\s*:\s*', '": ', re.sub(r"\s+:(?=\s|$)", ":", out)))
    out = re.sub(r"^(0: [^;,]+?),? (1: .+)$", r"\1; \2", out)
    if QUOTED_LIST.match(out):
        out = out.replace('"', "")
    return out


def read_csv(path):
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text, enc = raw.decode("utf-8-sig"), "utf-8（带 BOM）" if bom else "utf-8"
    except UnicodeDecodeError:
        text, enc = raw.decode("cp1252"), "cp1252"
    return list(csv.reader(io.StringIO(text, newline=""))), enc, text


def qi(name):
    return '"' + name.replace('"', '""') + '"'


# ---------------------------------------------------------------- 人工对照表

CATS = {  # 类别 -> 编号前缀
    "文件编码": "ENC", "列名对不上": "COL", "类型标注不符": "TYP", "外键声明": "FKD",
    "外键值对不上": "FKV", "说明缺失": "NOD", "说明错误": "ERR", "错别字": "SPL",
    "说明整理": "EDT", "编码对照": "COD", "缺失值写法": "MIS", "日期格式": "DAT",
    "数字存文本": "NUM", "取值不统一": "VAR", "截断": "CUT", "同义列": "SYN",
    "行含义": "ROW", "数据异常": "ODD", "写法提醒": "WRT",
}


def same(r):
    return r[0] == r[1]


def some(r):
    return bool(r[0])


def F(key, cat, why, d=None, v=None, sql=None, ok=None, ask=False, tip=None):
    """改官方说明。d/v 是新的 description/values；依据写在 why，能查的给 sql；tip 是同一问题要附带的提示。"""
    return dict(kind="fix", key=key, cat=cat, why=why, d=d, v=v, sql=sql, ok=ok, ask=ask, tip=tip)


def T(key, cat, tip, sql=None, ok=None, raw="", ask=False, mute=()):
    """写提示。tip 里的 {0}{1} 用 sql 第一行填；mute 关掉意思重复的自动提示。"""
    return dict(kind="tip", key=key, cat=cat, tip=tip, sql=sql, ok=ok, raw=raw, ask=ask, mute=mute)


def L(key, cat, raw, sql=None, ok=None, new="保留原值，只登记", ask=False):
    """只进台账，不进提示。"""
    return dict(kind="log", key=key, cat=cat, raw=raw, sql=sql, ok=ok, new=new, ask=ask)


def S(key, wrong, right, why, field="v"):
    """错别字：只替换这一处。"""
    return dict(kind="typo", key=key, wrong=wrong, right=right, why=why, field=field)


def same_as(col, other, sql, floor):
    """同义列：重合率现算，低于 floor 就中止。"""
    return T(col, "同义列", f"与 {other} 同义（{{0}}% 相同）", sql,
             ok=lambda r, f=floor: r[0] >= f)


FRPM_SAME = ('SELECT CAST(100.0*sum(f.{c} IS s.%s)/count(*) AS INT) FROM frpm f '
             'JOIN schools s USING(CDSCode) WHERE coalesce(f.{c},s.%s) IS NOT NULL')
SAT_SAME = ("SELECT CAST(100.0*sum(x.{c}=s.%s)/count(*) AS INT) FROM satscores x "
            "JOIN schools s ON s.CDSCode=printf('%%014d',x.cds) WHERE x.{c} IS NOT NULL")
STANDING = """WITH r AS (SELECT ra.year,ra.round,ra.raceId,re.%(k)s k,sum(re.points) p,
sum(ifnull(re.position,0)=1) w FROM results re JOIN races ra USING(raceId) WHERE ra.year>=1995 GROUP BY 3,4),
c AS (SELECT raceId,k,p,w,sum(p) OVER(PARTITION BY year,k ORDER BY round) cp,
sum(w) OVER(PARTITION BY year,k ORDER BY round) cw FROM r)
SELECT %(e)s,count(*),%(o)s FROM %(t)s d JOIN c ON c.raceId=d.raceId AND c.k=d.%(k)s"""


def standing(table, k, col):
    e, o = (("sum(abs(d.points-cp)<0.01)", "sum(abs(d.points-p)<0.01)") if col == "points"
            else ("sum(d.wins=cw)", "sum(d.wins=w)"))
    return STANDING % dict(k=k, e=e, o=o, t=table)


def team_class(col, num, low, mid, high):
    return F(f"Team_Attributes.{col}", "说明错误",
             "官方上档写 66-100，与中档 34-66 在 66 处重叠；数据里 66 全属中档，上档从 67 起",
             v=f"{low}: 1-33; {mid}: 34-66; {high}: 67-100",
             sql=f"SELECT min(CASE WHEN {col}='{high}' THEN {num} END),"
                 f"max(CASE WHEN {col}='{mid}' THEN {num} END),"
                 f"max(CASE WHEN {col}='{low}' THEN {num} END) FROM Team_Attributes",
             ok=lambda r: r[0] == 67 and r[1] == 66 and r[2] == 33)


def snapshot(key, who):
    t, c = key.split(".")
    return T(key, "行含义", f"同一{who}有多行（date 是记录日期，平均 {{0}} 行），直接联表会重复",
             f"SELECT round(1.0*count(*)/count(DISTINCT {c}),1) FROM {t}", ok=lambda r: r[0] > 2)


RULES = {
    "california_schools": [
        T("frpm.CDSCode|schools.CDSCode", "写法提醒", "14 位文本，前导 0 不能丢；=县 2 位+学区 5 位+学校 7 位",
          'SELECT count(*),sum("County Code"=substr(CDSCode,1,2) AND "District Code"=CAST(substr(CDSCode,3,5) AS INT)'
          ' AND "School Code"=substr(CDSCode,8)) FROM frpm', same, mute=("zero",)),
        F("frpm.County Name", "说明错误", "官方说明写成 County Code，实际是县名（Los Angeles 等 58 种），删去", d=""),
        T("frpm.School Code", "行含义", "'0000000' 是学区办公室行（{0} 行）",
          "SELECT count(*),sum(\"School Name\"='District Office') FROM frpm WHERE \"School Code\"='0000000'", same),
        same_as("frpm.County Name", "schools.County", FRPM_SAME % ("County", "County"), 95),
        same_as("frpm.District Name", "schools.District", FRPM_SAME % ("District", "District"), 95),
        same_as("frpm.School Name", "schools.School", FRPM_SAME % ("School", "School"), 95),
        same_as("frpm.District Type", "schools.DOCType", FRPM_SAME % ("DOCType", "DOCType"), 95),
        same_as("frpm.School Type", "schools.SOCType", FRPM_SAME % ("SOCType", "SOCType"), 95),
        same_as("frpm.Educational Option Type", "schools.EdOpsName", FRPM_SAME % ("EdOpsName", "EdOpsName"), 95),
        same_as("frpm.Charter School (Y/N)", "schools.Charter", FRPM_SAME % ("Charter", "Charter"), 95),
        same_as("frpm.Charter School Number", "schools.CharterNum", FRPM_SAME % ("CharterNum", "CharterNum"), 95),
        same_as("frpm.Charter Funding Type", "schools.FundingType", FRPM_SAME % ("FundingType", "FundingType"), 95),
        T("frpm.Low Grade|frpm.High Grade", "数字存文本", "文本，含 K、P、Adult，不能直接按数字比大小",
          "SELECT sum({c} IN ('K','P','Adult')) FROM frpm", some),
        S("frpm.Enrollment (K-12)", "12nd", "12th", "序数词拼写"),
        T("frpm.Percent (%) Eligible Free (K-12)|frpm.Percent (%) Eligible FRPM (K-12)"
          "|frpm.Percent (%) Eligible Free (Ages 5-17)|frpm.Percent (%) Eligible FRPM (Ages 5-17)",
          "写法提醒", "0–1 的小数，不是 0–100", "SELECT max({c})<=1 FROM frpm", some),
        L("frpm.Percent (%) Eligible Free (K-12)", "同义列", "等于 Free Meal Count (K-12) / Enrollment (K-12)",
          'SELECT count({c}),sum(abs({c}-"Free Meal Count (K-12)"/"Enrollment (K-12)")<1e-9) FROM frpm', same,
          new="核实列之间的计算关系，无需处理"),
        F("frpm.FRPM Count (Ages 5-17)", "说明整理", "官方为空；FRPM 的展开取自同一文件 FRPM Count (K-12) 行",
          d="Free or Reduced Price Meal Count (Ages 5-17)"),
        T("satscores.cds", "外键值对不上", "{0} 行少了前导 0（只有 13 位，县码 01–09），与 CDSCode 直接相等会联不上",
          "SELECT sum(cds NOT IN (SELECT CDSCode FROM schools)),"
          "sum(length(cds)=13 AND printf('%014d',cds) IN (SELECT CDSCode FROM schools)) FROM satscores", same,
          raw="如 1100170109835，schools 里是 01100170109835", ask=True, mute=("orphan",)),
        T("satscores.rtype", "行含义", "D=学区汇总行（sname 为 NULL），S=学校行；D 的 NumTstTakr 等于同学区各校之和，混用会重复计",
          "SELECT sum(d.n=s.n),count(*) FROM (SELECT dname,cname,NumTstTakr n FROM satscores WHERE rtype='D') d JOIN "
          "(SELECT dname,cname,sum(NumTstTakr) n FROM satscores WHERE rtype='S' GROUP BY 1,2) s USING(dname,cname)",
          lambda r: r[0] >= r[1] - 1 > 400, raw="官方只写 unuseful"),
        T("satscores.sname", "行含义", "NULL 的 {0} 行是学区汇总行（rtype='D'）；校名截断在 50 字符",
          "SELECT sum(sname IS NULL),sum(rtype='D'),max(length(sname)) FROM satscores",
          lambda r: r[0] == r[1] and r[2] == 50, mute=("null",)),
        same_as("satscores.sname", "schools.School", SAT_SAME % "School", 90),
        F("satscores.dname", "说明整理", "官方 column_name 写 district name，column_description 写 district segment，"
          "数据是学区名，取前者", d="district name"),
        same_as("satscores.dname", "schools.District", SAT_SAME % "District", 99),
        same_as("satscores.cname", "schools.County", SAT_SAME % "County", 99),
        S("satscores.enroll12", "12nd", "12th", "序数词拼写", "d"),
        T("satscores.enroll12", "说明错误", "看数据更像 12 年级单个年级人数：9–12 年级学校平均只占全校 {0}%",
          "SELECT CAST(round(100*avg(s.enroll12*1.0/f.\"Enrollment (K-12)\")) AS INT) FROM satscores s JOIN frpm f "
          "ON f.CDSCode=printf('%014d',s.cds) WHERE s.rtype='S' AND f.\"Low Grade\"='9' AND f.\"High Grade\"='12'",
          lambda r: 20 < r[0] < 35, raw="官方：enrollment (1st-12nd grade)", ask=True),
        T("satscores.AvgScrRead|satscores.AvgScrMath|satscores.AvgScrWrite|satscores.NumGE1500", "缺失值写法",
          "NumTstTakr≤10 的 {0} 行为 NULL",
          "SELECT sum({c} IS NULL),sum(NumTstTakr<=10) FROM satscores", same, mute=("null",)),
        F("satscores.NumGE1500", "说明整理", "去掉与 description 重复的一句；两列都是整数，照官方公式直接相除全得 0，补上类型转换",
          v="Excellence Rate = CAST(NumGE1500 AS REAL) / NumTstTakr",
          sql="SELECT count(*),sum(NumGE1500/NumTstTakr=0) FROM satscores WHERE NumTstTakr>0 AND NumGE1500 IS NOT NULL", ok=same),
        F("satscores.NumTstTakr", "说明整理", "values 与 description 同义，删去", v=""),
        F("schools.NCESDist", "说明整理", "原文 278 字符，压到 200 以内",
          d="7-digit National Center for Educational Statistics (NCES) school district identification number; "
            "the first 2 digits identify the state, the last 5 the school district"),
        F("schools.StatusType", "说明整理", "原文 422 字符，压到 300 以内",
          v="Active: in operation and providing instructional services; Closed: not in operation; Merged: combined "
            "with another district or districts; Pending: not opened yet, but plans to open within the next 9–12 months"),
        T("schools.School", "行含义", "NULL 的 {0} 行是学区级记录（CDSCode 末 7 位全 0），不是学校",
          "SELECT sum(School IS NULL),sum(School IS NULL AND substr(CDSCode,8)='0000000') FROM schools", same,
          mute=("null",)),
        T("schools.Charter", "行含义", "NULL 的 {0} 行是学区级记录",
          "SELECT sum(Charter IS NULL),sum(Charter IS NULL AND School IS NULL) FROM schools", same, mute=("null",)),
        F("schools.StreetAbr", "说明整理", "去掉与 description 重复的一句",
          v="Some records (primarily records of closed or retired schools) may not have data in this field"),
        F("schools.MailStreet", "说明整理", "说明放错在 value_description，移回 description；原文 336 字符，压缩",
          d="The unabbreviated mailing address of the school, district, or administrative authority",
          v="Some entities (primarily closed or retired schools) may not have data; unpopulated MailStreet cells "
            "were filled with Street data"),
        F("schools.MailStrAbr", "说明整理", "说明放错在 value_description，移回 description",
          d="the abbreviated mailing street address of the school, district, or administrative authority",
          v="unpopulated MailStrAbr cells were filled with StreetAbr data"),
        F("schools.MailCity", "说明整理", "说明放错在 value_description，移回 description",
          d="The city associated with the mailing address of the school, district, or administrative authority",
          v="unpopulated MailCity cells were filled with City data"),
        F("schools.MailZip", "说明整理", "说明放错在 value_description，移回 description",
          d="The zip code associated with the mailing address of the school, district, or administrative authority",
          v="unpopulated MailZip cells were filled with Zip data"),
        F("schools.MailState", "说明整理", "说明放错在 value_description，移回 description",
          d="The state within the mailing address", v="unpopulated MailState cells were filled with State data"),
        T("schools.Zip|schools.MailZip", "取值不统一", "5 位与 ZIP+4（如 '94544-1136'）混用，后者 {0} 行；按 5 位查用 substr(列,1,5)",
          "SELECT sum(length({c})=10),sum(length({c})=5) FROM schools", lambda r: r[0] > 1000 and r[1] > 1000),
        L("schools.OpenDate", "数据异常", "1980-07-01 占全部开办日期的 65%，像统一填的默认日期",
          "SELECT sum(OpenDate='1980-07-01'),count(OpenDate) FROM schools", lambda r: r[0] > r[1] / 2),
        T("schools.ClosedDate", "行含义", "StatusType='Merged' 也有 {0} 行有关闭日期，'Closed' 有 {1} 行没有",
          "SELECT sum(StatusType='Merged' AND ClosedDate IS NOT NULL),sum(StatusType='Closed' AND ClosedDate IS NULL) "
          "FROM schools", some),
        F("schools.FundingType", "说明整理", "取值已在 examples 列全；官方多写了 (California School)，数据里没有这几个字，"
          "只留缩写解释", v="CS = California School"),
        T("schools.CharterNum|frpm.Charter School Number", "写法提醒", "含 '00D2' 这类非数字编号",
          "SELECT sum({c} GLOB '*[A-Z]*') FROM {t}", some),
        F("schools.DOC", "说明整理", "原文 505 字符，去掉首尾说明句，只留编码",
          v="00 - County Office of Education; 02 - State Board of Education; 03 - Statewide Benefit Charter; "
            "31 - State Special Schools; 34 - Non-school Location; 52 - Elementary School District; 54 - Unified School "
            "District; 56 - High School District; 98 - Regional Occupational Center/Program"),
        T("schools.DOC", "编码对照", "42、58、99 官方未列，含义见 DOCType（一一对应）",
          "SELECT count(DISTINCT DOC),count(DISTINCT DOC||DOCType),sum(DOC IN ('42','58','99')) FROM schools", same),
        F("schools.DOCType", "说明整理", "values 只是指回 DOC 列，删去", v=""),
        F("schools.SOC", "说明整理", "原文 673 字符，按出现次数排，留前 13 个；11、13、15、31、67、98 合计不到 300 行，略去，文字见 SOCType",
          v="60 Elementary School; 66 High Schools; 62 Intermediate/Middle; 68 Continuation High; 09 Special Education; 69 "
            "Community Day; 70 Adult Education; 63 Alternative Schools of Choice; 65 K-12; 61 Elementary in 1 School "
            "District; 08 Preschool; 14 Juvenile Court; 64 Junior High; others see SOCType"),
        T("schools.SOC", "编码对照", "与 SOCType 一一对应；10 官方未列，是 County Community",
          "SELECT count(DISTINCT SOC),count(DISTINCT SOC||SOCType),max(CASE WHEN SOC='10' THEN SOCType END) FROM schools",
          lambda r: r[0] == r[1] and r[2] == "County Community"),
        F("schools.EdOpsCode", "说明整理", "原文 413 字符，去掉重复的 School，压到 300 以内",
          v="ALTSOC=Alternative School of Choice; COMM=County Community; COMMDAY=Community Day; CON=Continuation; "
            "JUV=Juvenile Court; OPP=Opportunity; YTH=Youth Authority; SSS=State Special; SPEC=Special Ed; "
            "TRAD=Traditional; ROP=Regional Occupational Program; HOMHOS=Home & Hospital; SPECON=Special Ed Consortia"),
        F("schools.EdOpsName", "说明整理", "说明句移到 description，values 改列取值",
          d="The Educational Option Name is the long text description of the type of education being offered", v=""),
        F("schools.GSoffered", "说明整理", "原文 307 字符，压到 200 以内",
          d="The lowest grade and the highest grade offered or supported by the school, district, or administrative "
            "authority; might differ from the grade span served", v="e.g. GSoffered = P-Adult while GSserved = K-12"),
        F("schools.GSserved", "说明整理", "原文 240/219 字符，去掉两处重复的句子",
          d="The lowest grade and the highest grade of student enrollment as reported in the most recent certified CALPADS "
            "Fall 1 data collection; may differ from the grade span offered",
          v="Only K-12 enrollment is reported through CALPADS; special programs at independent study, alternative "
            "education, and special education schools will often exceed the typical grade span"),
        T("schools.GSoffered|schools.GSserved", "写法提醒", "写法如 'K-12'、'9-12'，用半角连字符",
          "SELECT sum({c} LIKE '%-%'),sum({c} LIKE '%–%') FROM schools", lambda r: r[0] > 0 and r[1] == 0,
          raw="官方说明里用长破折号 K–12"),
        F("schools.Virtual", "说明整理", "原文 258/771 字符，压缩",
          d="The type of virtual instruction offered by the school (students and teachers are separated by time and/or "
            "location and interact via computers and/or telecommunications)",
          v="F = Exclusively Virtual; V = Primarily Virtual; C = Primarily Classroom; N = Not Virtual; P = Partial Virtual "
            "(retired, replaced by V and C beginning with the 2016–17 school year)"),
        T("schools.Virtual", "编码对照", "数据只有 N、P、F，没有 V、C",
          "SELECT sum(Virtual IN ('V','C')),0 FROM schools", same),
        F("schools.Magnet", "说明整理", "去掉重复解释",
          v="1 = Magnet; 0 = Not Magnet; preschools and adult education centers do not contain a magnet school indicator"),
        *[F(f"schools.{c}{n}", "说明整理", "官方只在 AdmFName2 写了 SAME as 1，指和第 1 组列含义相同，其余没写；按第 1 组的说明补上", v="",
            d=f"the {who} administrator's {what}")
          for n, who in ((2, "second"), (3, "third"))
          for c, what in (("AdmFName", "first name"), ("AdmLName", "last name"), ("AdmEmail", "email address"))],
        F("schools.LastUpdate", "说明整理", "说明放错在 value_description，移回 description",
          d="when is this record updated last time", v=""),
        L("schools.Longitude", "数据异常", "有学校坐标落在加州以外（经度大于 -114）",
          "SELECT sum(Longitude>-114),max(Longitude) FROM schools", some),
    ],
    "card_games": [
        T("cards.asciiName", "行含义", "只有 {0} 张名称带特殊字符的牌有值，查牌名用 name",
          "SELECT count(asciiName),sum(asciiName<>name) FROM cards", same, mute=("null",)),
        T("cards.availability|cards.frameEffects|cards.promoTypes|cards.keywords|cards.subtypes|cards.supertypes"
          "|cards.types|cards.printings", "写法提醒", "逗号分隔多值；查单个值用 ','||列||',' LIKE '%,值,%'，只写 '%值%' 会带出别的值",
          "SELECT sum({c} LIKE '%,%') FROM cards", some),
        T("cards.colorIdentity|cards.colorIndicator", "写法提醒", "逗号分隔多值（如 'G,W'）；= 'G' 只查到纯单色",
          "SELECT sum({c} LIKE '%,%') FROM cards", some),
        T("cards.colors", "写法提醒", "逗号分隔多值，顺序不固定（'U,W' 与 'W,U' 都有）；= 'G' 只查到纯单色",
          "SELECT sum(colors='U,W'),sum(colors='W,U') FROM cards", lambda r: r[0] and r[1]),
        F("cards.borderColor|cards.frameVersion", "说明整理", "官方只列取值，已由 examples 列全", v=""),
        F("cards.cardKingdomId", "说明错误", "这句说的是 colorIndicator，错位到这一行，删去", v=""),
        F("cards.convertedManaCost", "说明整理", "manaValue 属性在本库不存在，删去后半句",
          d="The converted mana cost of the card", sql="SELECT count(*),0 FROM pragma_table_info('cards') WHERE name='manaValue'",
          ok=same),
        L("cards.convertedManaCost", "数据异常", "有 1000000 的极端值（牌名 Gleemax，manaCost 同为 {1000000}）",
          "SELECT count(*),sum(manaCost='{1000000}') FROM cards WHERE convertedManaCost=1000000", same),
        F("cards.hand", "错别字", "neural 与 positive、negative 并列，应为 neutral；合并三行",
          v="A + or - character precedes an integer. positive maximum hand size: +1, +2, ...; negative: -1, ...; neutral: 0"),
        T("cards.hand|cards.life", "数字存文本", "文本；正数不带 + 号（'1' 而非 '+1'），比大小要 CAST",
          "SELECT sum({c} LIKE '+%'),0,count({c}) FROM cards", same, mute=("num",), raw="官方：A + or - character precedes an integer"),
        F("cards.hasContentWarning", "说明错误", "原文夹了半截 or Wizards of the Coast，且 sensitive 拼错",
          d="If the card marked by Wizards of the Coast for having sensitive content",
          v="0: doesn't have; 1: has sensitive content. Cards with this property may have missing or degraded properties "
            "and values."),
        F("cards.isReprint", "说明错误", "官方写 1: has not been，与 0 重复；数据里值为 1 的牌全都出现在多个系列",
          v="0: has not; 1: has been", sql="SELECT sum(isReprint=1),sum(isReprint=1 AND printings LIKE '%,%') FROM cards", ok=same),
        F("cards.isReserved", "说明错误", "原文把 Magic: The Gathering 拆断成不通的句子，且与 description 同义，删去", v=""),
        T("cards.layout", "编码对照", "数据里没有 'token'", "SELECT sum(layout='token'),0 FROM cards", same,
          raw='官方：For a token card, this will be "token"'),
        T("cards.leadershipSkills", "写法提醒", "字典样文本，查可作指挥官用 LIKE '%''commander'': True%'",
          "SELECT sum(leadershipSkills LIKE '%''commander'': True%') FROM cards", some),
        S("cards.loyalty", "unkown", "unknown", "拼写"),
        T("cards.loyalty", "数字存文本", "文本，含 'X'、'*'、'1d4+1'，比大小前先过滤再 CAST",
          "SELECT sum(loyalty IN ('X','*','1d4+1')) FROM cards", some),
        T("cards.name", "写法提醒", "双面/分体牌写成 'Fire // Ice'，单面名在 faceName",
          "SELECT sum(name LIKE '% // %') FROM cards WHERE faceName IS NOT NULL", some),
        T("cards.number", "数字存文本", "文本，部分带字母或 ★，不能直接按数字比大小",
          "SELECT sum(number GLOB '*[^0-9]*') FROM cards", some),
        F("cards.originalReleaseDate", "说明错误", "说明放错在 value_description，移回；数据不是 ISO 8601，删去该说法",
          d="The original release date for a promotional card printed outside of a cycle window, such as Secret Lair Drop "
            "promotions", v="", sql="SELECT sum(date(originalReleaseDate) IS NOT NULL),0 FROM cards", ok=same),
        F("cards.originalText", "说明整理", "说明放错在 value_description，移回 description",
          d="The text on the card as originally printed", v=""),
        F("cards.originalType", "说明整理", "说明放错在 value_description，移回 description",
          d="The type of the card as originally printed. Includes any supertypes and subtypes", v=""),
        F("cards.otherFaceIds", "说明整理", "说明放错在 value_description，移回 description",
          d="A list of card UUID's to this card's counterparts, such as transformed or melded faces", v=""),
        T("cards.otherFaceIds", "写法提醒", "指向 cards.uuid，多个用逗号分隔",
          "SELECT sum(otherFaceIds IN (SELECT uuid FROM cards)) FROM cards", some),
        T("cards.power|cards.toughness", "数字存文本", "文本，含 '*'、'1+*'、'?' 等非数字，比大小前先过滤再 CAST",
          "SELECT sum({c} IN ('*','1+*','?')) FROM cards", some),
        T("cards.side", "缺失值写法", "单面牌为 NULL", "SELECT sum(side IS NULL AND otherFaceIds IS NULL),sum(side IS NULL) FROM cards", same),
        F("cards.type", "说明错误", "官方列的是拆散的单词（含 Ever、See、You'll），不是本列取值；本列是整行类型文本", v=""),
        T("cards.type", "写法提醒", "整行类型文本（如 'Artifact Creature — Gnome'）；按大类筛选用 types",
          "SELECT sum(type LIKE '% — %') FROM cards", some),
        F("legalities.status", "说明错误", "官方写小写 legal/banned/restricted，数据首字母大写，取值已在 examples 列全", v="",
          sql="SELECT sum(status IN ('Legal','Banned','Restricted')),count(*) FROM legalities", ok=same),
        F("sets.mcmId", "错别字", "Marketset 应为 Market set，同表 mcmIdExtras 写作 Magic Card Market set",
          d="The Magic Card Market set identifier"),
        F("sets.type", "说明整理", "官方 22 种里数据只有 20 种，改列实际取值", v=""),
        F("set_translations.id", "说明错误", "每个系列有 10 行（10 种语言），id 是行号不是系列号",
          d="unique id identifying this translation record",
          sql="SELECT count(DISTINCT id),count(*),count(DISTINCT setCode) FROM set_translations",
          ok=lambda r: r[0] == r[1] > r[2]),
        L("cards.uuid", "说明错误", "官方标注 NOT USEFUL，但 foreign_data、legalities、rulings 都靠它关联",
          new="删去该标注，保留 description"),
        L("cards.types", "取值不统一", "有 1 行写成小写 instant，另有玩笑牌的 Eaturecray、Scariest,Creature,You’ll,Ever,See",
          "SELECT sum(types='instant'),sum(types='Eaturecray') FROM cards", some),
    ],
    "codebase_community": [
        T("comments.Score", "说明错误", "实际 0–{0}，超过 60 的只有 {1} 行",
          "SELECT max(Score),sum(Score>60),count(*) FROM comments", lambda r: r[1] < 10, raw="官方：0 到 100，60 以上为正面"),
        T("comments.UserId", "缺失值写法", "NULL 时评论者名字在 UserDisplayName",
          "SELECT sum(UserId IS NULL AND UserDisplayName IS NOT NULL) FROM comments", some),
        T("comments.UserDisplayName", "行含义", "只有 UserId 为 NULL 的行才有值，其余要联 users.DisplayName",
          "SELECT sum(UserDisplayName IS NOT NULL),sum(UserDisplayName IS NOT NULL AND UserId IS NULL) FROM comments", same),
        F("postHistory.CreationDate", "说明错误", "编辑类记录（类型 4、5、6）的时间全部晚于发帖时间，是这条历史的时间",
          d="the creation date of this history record",
          sql="SELECT sum(h.CreationDate>p.CreaionDate),count(*) FROM postHistory h JOIN posts p ON p.Id=h.PostId "
              "WHERE h.PostHistoryTypeId IN (4,5,6)", ok=same),
        F("postHistory.UserId", "说明错误", "编辑类记录的 UserId 常与发帖人不同，是做这次修改的人",
          d="the user who made this revision",
          sql="SELECT sum(h.UserId<>p.OwnerUserId),count(*) FROM postHistory h JOIN posts p ON p.Id=h.PostId", ok=some),
        L("postHistory.RevisionGUID", "缺失值写法", "全 0 的 GUID 是占位值",
          "SELECT sum(RevisionGUID='00000000-0000-0000-0000-000000000000') FROM postHistory", some),
        T("posts.CreaionDate", "写法提醒", "列名就拼作 CreaionDate，照抄"),
        T("posts.LasActivityDate", "写法提醒", "列名就拼作 LasActivityDate，照抄"),
        T("posts.PostTypeId", "编码对照", "官方未说明。看数据 1=提问（有 Title），2=回答（有 ParentId），4/5=标签摘要/标签 wiki",
          "SELECT count(*),sum((PostTypeId=1)=(Title IS NOT NULL) AND (PostTypeId=2)=(ParentId IS NOT NULL)),"
          "(SELECT sum(p.PostTypeId=4) FROM tags t JOIN posts p ON p.Id=t.ExcerptPostId),"
          "(SELECT sum(p.PostTypeId=5) FROM tags t JOIN posts p ON p.Id=t.WikiPostId) FROM posts",
          lambda r: r[0] == r[1] and r[2] == 595 and r[3] == 596),
        T("posts.ViewCount|posts.Title|posts.AnswerCount", "行含义", "只有提问帖（PostTypeId=1）有值",
          "SELECT sum({c} IS NOT NULL),sum(PostTypeId=1) FROM posts", same, mute=("null",)),
        T("posts.Tags", "写法提醒", "形如 '<r><regression>'，查标签用 LIKE '%<r>%'；只有提问帖有值",
          "SELECT sum(Tags LIKE '<%>'),sum(PostTypeId=1) FROM posts", same, mute=("null",)),
        T("posts.ParentId", "行含义", "只有回答帖（PostTypeId=2）有值，指向所答的提问帖",
          "SELECT sum(ParentId IS NOT NULL),sum(PostTypeId=2) FROM posts", same, mute=("null",)),
        T("posts.AcceptedAnswerId", "行含义", "只有提问帖有值",
          "SELECT count(AcceptedAnswerId),sum(AcceptedAnswerId IS NOT NULL AND PostTypeId=1) FROM posts", same),
        T("posts.FavoriteCount", "缺失值写法", "无人收藏多记为 NULL，也有 {0} 行记 0",
          "SELECT sum(FavoriteCount=0) FROM posts", some),
        S("posts.ClosedDate", "CloseDate", "ClosedDate", "列名写漏 d"),
        T("posts.OwnerUserId", "缺失值写法", "NULL 时作者名在 OwnerDisplayName",
          "SELECT sum(OwnerUserId IS NULL AND OwnerDisplayName IS NOT NULL) FROM posts", some),
        T("posts.OwnerDisplayName|posts.LastEditorDisplayName", "行含义", "绝大多数行为 NULL，显示名要联 users.DisplayName",
          "SELECT sum({c} IS NULL)>0.9*count(*) FROM posts", some, mute=("null",)),
        T("users.DisplayName", "行含义", "不唯一（如 'Chris' 有 {0} 人）",
          "SELECT sum(DisplayName='Chris') FROM users", lambda r: r[0] > 1),
        T("users.AccountId", "行含义", "不是用户主键，联表用 Id",
          "SELECT sum(AccountId<>Id)>0.9*count(*) FROM users", some),
        T("users.WebsiteUrl", "缺失值写法", "含 'http://none'、'http://N/A' 等占位值（{0} 行）",
          "SELECT count(*) FROM users WHERE lower(WebsiteUrl) IN ('http://none','http://n/a','http://-','http://na')", some),
        T("users.Location", "取值不统一", "自由填写，同一地点写法不一，精确匹配会漏",
          "SELECT sum(Location='Rio De Janeiro, Brazil'),sum(Location='Rio de Janeiro, Brazil') FROM users",
          lambda r: r[0] and r[1]),
        T("votes.BountyAmount", "行含义", "只有 VoteTypeId 为 8、9 的行有值",
          "SELECT count(BountyAmount),sum(BountyAmount IS NOT NULL AND VoteTypeId IN (8,9)) FROM votes", same),
        T("votes.UserId", "行含义", "只有 VoteTypeId 为 5、8 的行有值",
          "SELECT count(UserId),sum(VoteTypeId IN (5,8)) FROM votes", same),
    ],
    "debit_card_specializing": [
        T("products.Description", "写法提醒", "名称多为捷克语（如 'Ostatni zbozi'），用英文词多半查不到",
          "SELECT sum(Description='Ostatni zbozi') FROM products", some),
        T("transactions_1k.Amount", "数据异常", "有 {0} 行为 0（Price 仍大于 0），作除数得 NULL",
          "SELECT sum(Amount=0),sum(Amount=0 AND Price>0) FROM transactions_1k", same),
        F("transactions_1k.Price", "说明错误", "官方公式把 Price 当单价；数据里同一商品（ProductID=2、CZK 客户、Amount>5）的 Price/Amount 几乎不变而 Price 差几十倍，是整笔金额",
          v="", ask=True, tip="已是整笔金额，不要再乘 Amount；单价 = Price / Amount（官方写 total price = Amount x Price，和数据不符）",
          sql="SELECT round(min(Price/Amount),1),round(max(Price/Amount),1),min(Price),max(Price),count(*) FROM transactions_1k t "
              "JOIN customers c USING(CustomerID) WHERE ProductID=2 AND Amount>5 AND Currency='CZK'",
          ok=lambda r: r[1] / r[0] < 1.3 and r[3] / r[2] > 20 and r[4] > 500),
        T("yearmonth.Consumption", "数据异常", "有 {0} 行为负", "SELECT sum(Consumption<0) FROM yearmonth", some),
        L("yearmonth.Consumption", "数据异常", "EUR 客户的均值约为 CZK 客户的 1/12，疑似按各自币种记账，官方未说明单位",
          "SELECT round(avg(CASE WHEN Currency='CZK' THEN Consumption END)),round(avg(CASE WHEN Currency='EUR' THEN "
          "Consumption END)) FROM yearmonth JOIN customers USING(CustomerID)", some),
    ],
    "european_football_2": [
        T("Match.country_id", "同义列", "与 league_id 的值完全相同",
          "SELECT count(*),sum(country_id=league_id) FROM Match", same),
        T("Match.league_id", "同义列", "与 country_id 的值完全相同",
          "SELECT count(*),sum(country_id=league_id) FROM Match", same),
        T("Match.goal", "写法提醒", "XML 事件文本，不是进球数；比分用 home_team_goal、away_team_goal",
          "SELECT count(goal),sum(goal LIKE '%<goal%') FROM Match", same),
        T("Match.shoton|Match.shotoff|Match.foulcommit|Match.cross|Match.corner|Match.possession", "写法提醒",
          "XML 事件文本，不是数字；{0} 行只有空标签，是整场没记录，不是 0 次",
          "SELECT sum({c} LIKE '<% />' AND length({c})<20),sum(shoton='<shoton />' AND corner='<corner />' AND possession="
          "'<possession />'),count({c}),sum(ltrim({c}) LIKE '<%') FROM Match", lambda r: r[1] > 0.99 * r[0] and r[2] == r[3]),
        T("Match.card", "写法提醒", "XML 事件文本，不是数字；{0} 行只有空标签",
          "SELECT sum(card='<card />'),count(card),sum(ltrim(card) LIKE '<%') FROM Match", lambda r: r[1] == r[2]),
        T("Player.height", "写法提醒", "单位厘米（{0}–{1}）", "SELECT min(height),max(height) FROM Player",
          lambda r: r[0] > 140 and r[1] < 230),
        T("Player.weight", "写法提醒", "单位应是磅：{0}–{1}，按千克算平均 BMI 高达 {2}",
          "SELECT min(weight),max(weight),round(avg(weight*10000.0/(height*height)),1) FROM Player", lambda r: r[2] > 45),
        F("Player.birthday", "说明整理", "去掉格式示例，格式写进提示",
          v="Player A is older than player B means that A's birthday is earlier than B's"),
        T("Player.player_name", "行含义", "有重名（{0} 个名字对应多人）",
          "SELECT count(*) FROM (SELECT 1 FROM Player GROUP BY player_name HAVING count(*)>1)", some),
        F("Player_Attributes.id", "说明错误", "id 每行不同，而同一球员有多行，不是球员编号",
          d="the unique id for this attribute record", sql="SELECT count(DISTINCT id),count(*),count(DISTINCT player_api_id) "
          "FROM Player_Attributes", ok=lambda r: r[0] == r[1] > r[2]),
        F("Team_Attributes.id", "说明错误", "id 每行不同，而同一球队有多行，不是球队编号",
          d="the unique id for this attribute record", sql="SELECT count(DISTINCT id),count(*),count(DISTINCT team_api_id) "
          "FROM Team_Attributes", ok=lambda r: r[0] == r[1] > r[2]),
        snapshot("Player_Attributes.player_api_id", "球员"),
        snapshot("Team_Attributes.team_api_id", "球队"),
        T("Player_Attributes.player_fifa_api_id", "外键值对不上", "{0} 行与 Player 表的值不同，联表用 player_api_id",
          "SELECT count(*) FROM Player_Attributes a JOIN Player p USING(player_api_id) "
          "WHERE a.player_fifa_api_id<>p.player_fifa_api_id", some, mute=("orphan",)),
        L("Player_Attributes.date", "行含义", "同一球员同一天有多条记录",
          "SELECT count(*) FROM (SELECT 1 FROM Player_Attributes GROUP BY player_api_id,date HAVING count(*)>1)", some),
        T("Player_Attributes.attacking_work_rate", "取值不统一", "除 high/medium/low 外有 {0} 行脏值（文本 'None'、'norm'、'y'、'le'、'stoc'）",
          "SELECT sum(attacking_work_rate NOT IN ('high','medium','low')),"
          "sum(attacking_work_rate IN ('None','norm','y','le','stoc')) FROM Player_Attributes", same),
        T("Player_Attributes.defensive_work_rate", "取值不统一", "除 high/medium/low 外有 {0} 行脏值（'_0'、'o'、'1'、'ormal' 等 16 种）",
          "SELECT sum(defensive_work_rate NOT IN ('high','medium','low')),count(DISTINCT defensive_work_rate)-3 "
          "FROM Player_Attributes", lambda r: r[1] == 16),
        S("Player_Attributes.crossing", "Higher potential score", "Higher score", "从 potential 列照抄来的，这里说的是 crossing"),
        F("Player_Attributes.preferred_foot", "说明整理", "官方只列取值，已由 examples 列全", v=""),
        F("Player_Attributes.gk_handling", "说明错误", "官方写成 diving（gk_diving 的说明），column_name 是 goalkeep handling",
          d="the player's goalkeep handling score"),
        S("Player_Attributes.marking", "markingscore", "marking score", "漏空格", "d"),
        T("Team.team_long_name", "行含义", "{0} 个队名各对应两个 team_api_id",
          "SELECT count(*) FROM (SELECT 1 FROM Team GROUP BY team_long_name HAVING count(*)>1)", some),
        T("Team.team_short_name", "行含义", "不唯一（{0} 个缩写对应多队）",
          "SELECT count(*) FROM (SELECT 1 FROM Team GROUP BY team_short_name HAVING count(*)>1)", some),
        T("Team.team_fifa_api_id", "行含义", "有 {0} 个值重复，联表用 team_api_id",
          "SELECT count(*) FROM (SELECT 1 FROM Team WHERE team_fifa_api_id IS NOT NULL GROUP BY team_fifa_api_id "
          "HAVING count(*)>1)", some),
        T("Team_Attributes.team_fifa_api_id", "行含义", "在 Team 里有重复值，联表用 team_api_id",
          "SELECT count(team_fifa_api_id)-count(DISTINCT team_fifa_api_id) FROM Team", some),
        S("Team_Attributes.buildUpPlaySpeed", "1-00", "1-100", "同表各档上限都是 100"),
        team_class("buildUpPlaySpeedClass", "buildUpPlaySpeed", "Slow", "Balanced", "Fast"),
        team_class("buildUpPlayDribblingClass", "buildUpPlayDribbling", "Little", "Normal", "Lots"),
        team_class("buildUpPlayPassingClass", "buildUpPlayPassing", "Short", "Mixed", "Long"),
        team_class("chanceCreationPassingClass", "chanceCreationPassing", "Safe", "Normal", "Risky"),
        team_class("chanceCreationCrossingClass", "chanceCreationCrossing", "Little", "Normal", "Lots"),
        team_class("chanceCreationShootingClass", "chanceCreationShooting", "Little", "Normal", "Lots"),
        team_class("defencePressureClass", "defencePressure", "Deep", "Medium", "High"),
        team_class("defenceAggressionClass", "defenceAggression", "Contain", "Press", "Double"),
        team_class("defenceTeamWidthClass", "defenceTeamWidth", "Narrow", "Normal", "Wide"),
        T("Team_Attributes.buildUpPlayDribblingClass", "缺失值写法", "buildUpPlayDribbling 为 NULL 的 {0} 行，这里也写成 'Little'",
          "SELECT sum(buildUpPlayDribbling IS NULL),sum(buildUpPlayDribbling IS NULL AND buildUpPlayDribblingClass='Little') "
          "FROM Team_Attributes", same),
        F("Team_Attributes.buildUpPlayPositioningClass|Team_Attributes.chanceCreationPositioningClass"
          "|Team_Attributes.defenceDefenderLineClass", "说明整理", "官方只列取值，已由 examples 列全", v=""),
    ],
    "financial": [
        S("account.frequency", "acount", "account", "拼写", "d"),
        F("disp.type", "说明错误", "官方把三个取值连成一串且无解释；USER 不在数据中；后半句主语缺失，写明是缺的，不猜指哪一种",
          v="only one of the types has the right to issue permanent orders or apply for loans (the official note does not say which)",
          sql="SELECT sum(type='USER'),0 FROM disp", ok=same),
        T("disp.type", "行含义", "每个账户恰有一个 'OWNER'",
          "SELECT count(*),sum(n=1) FROM (SELECT sum(type='OWNER') n FROM disp GROUP BY account_id)", same),
        T("client.district_id", "行含义", "和账户的 account.district_id 不一定相同（{0} 个户主里 {1} 个不同）",
          "SELECT count(*),sum(c.district_id<>a.district_id) FROM disp d JOIN client c USING(client_id) "
          "JOIN account a USING(account_id) WHERE d.type='OWNER'", lambda r: r[0] > r[1] > 0),
        F("district.A5", "说明整理", "真正的含义在 column_name，column_description 只写了层级关系",
          d="no. of municipalities with inhabitants < 499", v="municipality < district < region"),
        F("district.A6", "说明整理", "真正的含义在 column_name，column_description 只写了层级关系",
          d="no. of municipalities with inhabitants 500-1999", v="municipality < district < region"),
        F("district.A7", "说明整理", "真正的含义在 column_name，column_description 只写了层级关系",
          d="no. of municipalities with inhabitants 2000-9999", v="municipality < district < region"),
        F("district.A8", "说明整理", "真正的含义在 column_name，column_description 只写了层级关系",
          d="no. of municipalities with inhabitants > 10000", v="municipality < district < region"),
        T("district.A10", "写法提醒", "百分数，0–100", "SELECT max(A10) FROM district", lambda r: 1 < r[0] <= 100),
        F("order.account_to", "说明错误", "两位字母代码说的是 bank_to，本列是整数账号，移过去", v=""),
        F("order.bank_to", "说明错误", "从 account_to 行移来",
          v="each bank has unique two-letter code",
          sql="SELECT count(*),sum(bank_to GLOB '[A-Z][A-Z]') FROM \"order\"", ok=same),
        T("order.order_id|order.account_id", "写法提醒", '表名 order 是关键字，要写成 "order"'),
        S("trans.k_symbol", "insurrance", "insurance", "拼写"),
        T("trans.type", "编码对照", "'VYBER' 有 {0} 行，官方未列；operation 同为取现，算支出要和 'VYDAJ' 一起",
          "SELECT sum(type='VYBER'),sum(type='VYBER' AND operation='VYBER') FROM trans", same),
        T("trans.operation", "缺失值写法", "NULL 的行全是利息入账（k_symbol='UROK'）",
          "SELECT sum(operation IS NULL),sum(operation IS NULL AND k_symbol='UROK') FROM trans", same),
        T("trans.k_symbol", "缺失值写法", "缺失有两种：NULL 和一个空格 ' '（{0} 行）",
          "SELECT sum(k_symbol=' ') FROM trans", some, mute=("ws",)),
        T("trans.account", "缺失值写法", "0 表示没有对方账户（{0} 行，bank 都是 NULL）",
          "SELECT sum(account=0),sum(account=0 AND bank IS NULL) FROM trans", same),
        L("loan.amount", "说明错误", "官方写 US dollar，但这是捷克银行数据，库内没有币种信息，无法证实",
          new="保留官方原文，只登记"),
        L("loan.payments", "同义列", "amount = payments × duration，全部成立",
          "SELECT count(*),sum(abs(amount-payments*duration)<1.01) FROM loan", same, new="核实列之间的计算关系，无需处理"),
    ],
    "formula_1": [
        T("circuits.circuitId", "外键值对不上", "races 里 circuitId=1 的 {0} 场（澳大利亚站）在本表没有记录",
          "SELECT count(*),sum(name='Australian Grand Prix') FROM races WHERE circuitId NOT IN (SELECT circuitId FROM circuits)", same),
        F("constructors.url", "说明整理", "原句只是说点开网址看介绍，无取值信息", v=""),
        T("constructors.nationality", "取值不统一", "多为形容词（'British'），但有 'Belgium'、'Hong Kong'、'New Zealand'",
          "SELECT sum(nationality IN ('Belgium','Hong Kong','New Zealand')) FROM constructors", some),
        F("constructorStandings.constructorId", "说明错误", "官方写成 which id，本列外键指向 constructors",
          d="id number identifying which constructors"),
        *[F(f"{t}.{col}", "说明错误", why, d=d, ask=True, tip=tip, sql=standing(t, k, col), ok=lambda r: r[0] > 0.99 * r[1] > r[2])
          for t, k in (("constructorStandings", "constructorId"), ("driverStandings", "driverId"))
          for col, d, why, tip in (
              ("points", "championship points accumulated in the season up to and including this race",
               "1995 年后的行（几乎）全部等于赛季内到该场为止的累计分，不是官方说的单场分（三个数：等于累计、总行数、等于单场）",
               f"赛季累计分，跨场求和会重复；单场得分用 {'constructorResults' if t == 'constructorStandings' else 'results'}.points"),
              ("wins", "number of wins accumulated in the season up to and including this race",
               "官方只写 wins；1995 年后的行（几乎）全部等于赛季累计胜场（三个数：等于累计、总行数、等于单场）",
               "赛季累计胜场，跨场求和会重复"))],
        F("constructorStandings.position", "说明错误", "官方写 position or track of circuits；数据是按积分排的名次",
          d="position in the constructor standings after this race",
          sql="SELECT sum(a.points<b.points)<0.01*count(*) FROM constructorStandings a JOIN constructorStandings b "
              "ON a.raceId=b.raceId AND b.position=a.position+1", ok=some),
        F("driverStandings.position", "说明错误", "官方写 position or track of circuits；数据是按积分排的名次",
          d="position in the driver standings after this race",
          sql="SELECT sum(a.points<b.points)<0.01*count(*) FROM driverStandings a JOIN driverStandings b "
              "ON a.raceId=b.raceId AND b.position=a.position+1 WHERE a.raceId<300", ok=some),
        F("constructorStandings.positionText|driverStandings.positionText", "说明整理", "去掉 not quite useful",
          v="same with position"),
        T("constructorStandings.positionText", "取值不统一", "{0} 行是 'E'，不是名次",
          "SELECT sum(positionText='E') FROM constructorStandings", some),
        L("driverStandings.raceId", "说明错误", "官方 column_name 写成 constructor Reference name，与列无关",
          new="不采用，只用 column_description"),
        T("drivers.code", "行含义", "不唯一（'VER'、'MAG'、'BIA' 各两人）",
          "SELECT count(*),3 FROM (SELECT 1 FROM drivers WHERE code IS NOT NULL GROUP BY code HAVING count(*)>1)", same),
        F("lapTimes.position", "说明错误", "官方写 position or track of circuits；数据是每圈内 1..n 的名次",
          d="position of the driver on this lap",
          sql="SELECT count(*),sum(position=r) FROM (SELECT position,rank() OVER(PARTITION BY raceId,lap ORDER BY position) r "
              "FROM lapTimes WHERE raceId<60)", ok=same),
        T("lapTimes.time", "数字存文本", "文本 M:SS.mmm，比快慢用 milliseconds",
          "SELECT count(*),count(milliseconds) FROM lapTimes", same),
        F("pitStops.time", "说明整理", "exact time 是说明不是取值，移到 description", d="exact time of the pit stop", v=""),
        F("pitStops.duration", "说明整理", "官方写 seconds/", v="unit: seconds"),
        T("pitStops.duration", "数字存文本", "文本，{0} 行是 M:SS.mmm；比长短用 milliseconds",
          "SELECT sum(duration LIKE '%:%') FROM pitStops", some, mute=("num",)),
        F("qualifying.qualifyId", "说明错误", "这段是冲刺排位赛的背景介绍，与编号列无关，删去", v=""),
        F("qualifying.position", "说明错误", "官方写 position or track of circuit；前 10 名与 q3 名次基本一致",
          d="qualifying position",
          sql="SELECT sum(position=r)>0.98*count(*) FROM (SELECT position,rank() OVER(PARTITION BY raceId ORDER BY q3) r FROM "
              "qualifying WHERE q3<>'')", ok=some),
        F("qualifying.q1", "说明错误", "原文 479 字符，且把 Q3 的规则安到 Q1（称 Q1 决定杆位和前 10）；前 10 名里名次等于 q1 名次的只有约 14%",
          v="in minutes / seconds / ...; all 20 F1 drivers participate in Q1, those in the top 15 move on to Q2, the five "
            "slowest drivers are eliminated and start in the last five positions on the grid",
          sql="SELECT sum(position=r)<0.2*count(*) FROM (SELECT raceId,position,rank() OVER(PARTITION BY raceId ORDER BY q1) r "
              "FROM qualifying WHERE q1<>'' AND raceId IN (SELECT raceId FROM qualifying WHERE q3<>'')) WHERE position<=10",
          ok=some),
        F("qualifying.q2", "说明错误", "原文 325 字符，且把进入 Q3 写成 move on to Q1",
          v="in minutes / seconds / ...; only top 15 in the q1 has the record of q2; the five outside of the top 10 are "
            "eliminated and start the race from 11th to 15th"),
        L("qualifying.q2", "行含义", "官方说 15 人进 Q2，数据里每场有 q2 成绩的人数并不固定",
          "SELECT min(n),max(n) FROM (SELECT count(*) n FROM qualifying WHERE q2<>'' GROUP BY raceId)",
          lambda r: r[0] < 15 < r[1]),
        T("qualifying.q1", "取值不统一", "文本 M:SS.mmm；有一行 '{0}'，MIN/升序会先取到它",
          "SELECT min(q1) FROM qualifying", lambda r: r[0] == "16:42.640"),
        T("qualifying.q2|qualifying.q3", "缺失值写法", "文本 M:SS.mmm；{0} 行是空字符串 ''，MIN/升序会先取到，要排除",
          "SELECT sum({c}='') FROM qualifying", some, mute=("empty",)),
        L("qualifying.q2", "取值不统一", "1 行写成 1:48:552，末位分隔符应为小数点",
          "SELECT sum(q2 LIKE '%:%:%') FROM qualifying", some),
        F("races.date", "说明错误", "官方写 duration time，数据是比赛日期（每场一个 YYYY-MM-DD）", d="date of the race",
          sql="SELECT count(*),sum(date(date)=date) FROM races", ok=same),
        T("races.time", "缺失值写法", "2005 年以前全为 NULL",
          "SELECT sum(time IS NOT NULL AND year<2005),0 FROM races", same),
        T("results.grid", "缺失值写法", "0（{0} 行）多为未获发车资格，不是最前，取最小要排除",
          "SELECT sum(grid=0),sum(grid=0 AND statusId IN (SELECT statusId FROM status WHERE status IN "
          "('Did not qualify','Did not prequalify','Withdrew'))) FROM results", lambda r: r[1] > 0.9 * r[0]),
        F("results.position", "说明错误", "官方夹带 or track of circuits，与数据无关", d="The finishing position"),
        T("results.position", "缺失值写法", "NULL 表示没有名次（多为未完赛），要完整排序用 positionOrder",
          "SELECT sum(positionOrder IS NULL),0 FROM results", same),
        T("results.positionText", "编码对照", "没有名次的写成字母 R、F、W、N、D、E（{0} 行），官方未说明含义",
          "SELECT sum(positionText GLOB '[RFWNDE]'),sum(positionText GLOB '[A-Z]' AND position IS NULL) FROM results", same),
        L("results.position", "数据异常", "有几行 position 为 NULL，positionText 却是数字名次",
          "SELECT sum(position IS NULL AND positionText GLOB '[0-9]*') FROM results", some),
        F("results.time", "说明整理", "原文 307 字符，压缩；millionsecond 是拼写错误",
          v="If the value exists, the driver finished the race. The champion shows the total time; the other drivers' actual "
            "time is the time of the champion plus the value in this cell"),
        T("results.time", "数字存文本", "冠军是总用时（如 '1:34:50.616'），其余是差距（如 '+5.478'）；比大小用 milliseconds",
          "SELECT sum(position>1 AND time LIKE '+%'),sum(position>1 AND time IS NOT NULL) FROM results", same),
        F("results.milliseconds", "说明整理", "与 description 重复，删去", v=""),
        F("results.rank", "说明错误", "官方写 starting rank；实际几乎都等于按最快圈排的名次，和发车位 grid 对不上（三个数：总行数、等于最快圈名次、等于 grid）",
          d="rank of the driver's fastest lap in this race (1 = fastest)",
          sql="SELECT count(*),sum(rank=k),sum(rank=grid) FROM (SELECT rank,grid,rank() OVER (PARTITION BY raceId ORDER BY "
              "fastestLapTime) k FROM results WHERE rank>0 AND fastestLapTime IS NOT NULL)",
          ok=lambda r: r[1] > 0.99 * r[0] > 5 * r[2]),
        T("results.rank", "缺失值写法", "0（{0} 行）表示没有最快圈成绩，不是第 1",
          "SELECT sum(rank=0),sum(rank=0 AND fastestLapTime IS NULL) FROM results", same),
        T("results.fastestLapTime", "数字存文本", "文本 M:SS.mmm", "SELECT sum(fastestLapTime LIKE '_:__.___') FROM results", some),
        F("results.fastestLapSpeed", "说明整理", "官方写 (km / h)", v="unit: km/h"),
        T("results.fastestLapSpeed", "数字存文本", "数字存成文本，直接取 MAX 得 '{0}'，实际最大 {1}，要 CAST",
          "SELECT max(fastestLapSpeed),max(CAST(fastestLapSpeed AS REAL)) FROM results", lambda r: float(r[0]) < r[1],
          mute=("num",)),
        F("seasons.year", "说明错误", "官方照抄成 race ID；数据是 1950–2017 的年份，races.year 引用它", d="year of the season",
          sql="SELECT count(*),sum(year BETWEEN 1950 AND 2017) FROM seasons", ok=same),
        T("status.status", "行含义", "被套圈但仍有名次的是 '+1 Lap'、'+2 Laps' 等，不算 'Finished'",
          "SELECT sum(position IS NOT NULL)>0.99*count(*) FROM results JOIN status USING(statusId) WHERE status LIKE '+% Lap%'", some),
        L("drivers.driverRef", "取值不统一", "只有 3 个引用名带大写（Cannoc、Changy、scott_Brown），其余全小写",
          "SELECT sum(driverRef<>lower(driverRef)) FROM drivers", some),
    ],
    "student_club": [
        T("budget.event_status", "同义列", "与 event.status 完全一致",
          "SELECT count(*),sum(b.event_status=e.status) FROM budget b JOIN event e ON e.event_id=b.link_to_event", same),
        F("budget.event_status", "说明整理", "原文 339 字符，压到 300 以内",
          v="Closed: the event is closed, the spent and the remaining won't change anymore; Open: the event is already opened, "
            "the spent and the remaining will change with new expenses; Planning: the event is not started yet but is planning"),
        F("event.status", "说明整理", "官方只列取值，已由 examples 列全", v=""),
        L("budget.spent", "同义列", "等于 expense.cost 按 link_to_budget 的合计；amount = spent + remaining，全部成立",
          "SELECT count(*),sum(abs(b.spent-ifnull(x.s,0))<0.005 AND abs(amount-spent-remaining)<0.005) FROM budget b LEFT JOIN "
          "(SELECT link_to_budget k,sum(cost) s FROM expense GROUP BY 1) x ON x.k=b.budget_id", same,
          new="核实列之间的计算关系，无需处理"),
        F("expense.expense_id", "说明错误", "官方写成 income 的编号，本列是 expense 表主键", d="unique id of expense"),
        S("expense.expense_description", "spend for", "spent for", "时态", "d"),
        T("expense.approved", "编码对照", "文本 'true'；数据里没有 'false'，另有 {0} 行 NULL",
          "SELECT sum(approved IS NULL),sum(approved='false') FROM expense", lambda r: r[0] == 1 and r[1] == 0, mute=("null",)),
        T("income.source", "写法提醒", "数据拼作 'School Appropration'，照抄",
          "SELECT sum(source='School Appropration') FROM income", some),
        S("major.college", "The name college", "The name of the college", "漏词", "d"),
        F("member.last_name", "说明整理", "去掉重复举例", v="full name is first_name + last_name, e.g. Angela Sanders"),
        S("member.t_shirt_size", "lager", "larger", "拼写"),
        T("member.zip|zip_code.zip_code", "写法提醒", "整数，前导 0 已丢（{0} 行不足 5 位，如 {1} 即 {2}）",
          "SELECT sum({c}<10000),min({c}),printf('%05d',min({c})) FROM {t}", some),
        T("zip_code.county", "取值不统一", "'Doña Ana County' 有 {0} 行的 ñ 已损坏，用 LIKE 'Do%Ana County'",
          "SELECT sum(county LIKE 'Do_a Ana County' AND county NOT IN ('Dona Ana County','Doña Ana County')) FROM zip_code", some),
    ],
    "superhero": [
        F("alignment.alignment", "说明整理", "原文 817 字符，只留每个取值的含义",
          v="Good: typically kind, selfless, and dedicated to protecting others; Neutral: may not always prioritize the greater "
            "good, but not necessarily evil; Bad: typically selfish, manipulative, and willing to harm others"),
        T("alignment.alignment", "缺失值写法", "没有英雄用 'N/A'；缺阵营的 {1} 名在 superhero.alignment_id 里是 NULL",
          "SELECT (SELECT count(*) FROM superhero s JOIN alignment a ON a.id=s.alignment_id WHERE a.alignment='N/A'),"
          "(SELECT count(*) FROM superhero WHERE alignment_id IS NULL)", lambda r: r[0] == 0 < r[1]),
        T("gender.gender", "缺失值写法", "性别不明写成文本 'N/A'（{0} 名英雄），不是 NULL",
          "SELECT count(*) FROM superhero s JOIN gender g ON g.id=s.gender_id WHERE g.gender='N/A'", some),
        F("attribute.attribute_name|race.race|superhero.full_name|hero_power.power_id", "说明整理",
          "原文是一段名词解释，不涉及取值，删去", v=""),
        F("hero_attribute.hero_id", "说明整理", "换行改成分号", d="the id of the hero; maps to superhero(id)"),
        F("hero_attribute.attribute_id", "说明整理", "换行改成分号", d="the id of the attribute; maps to attribute(id)"),
        F("hero_power.hero_id", "说明整理", "换行改成分号", d="the id of the hero; maps to superhero(id)"),
        F("hero_power.power_id", "说明整理", "换行改成分号", d="the id of the power; maps to superpower(id)"),
        F("hero_attribute.attribute_value", "说明整理", "原文 331 字符，去掉举例",
          v="a higher attribute value means that the superhero is more skilled or powerful in that area compared to other "
            "superheroes"),
        T("publisher.publisher_name", "缺失值写法", "id=1 的名称是空字符串 ''（{0} 名英雄用它）",
          "SELECT count(*) FROM superhero WHERE publisher_id=(SELECT id FROM publisher WHERE publisher_name='' AND id=1)", some,
          mute=("empty",)),
        T("race.race", "缺失值写法", "'-' 是文本取值，不是 NULL（{0} 名英雄用它）",
          "SELECT count(*) FROM superhero WHERE race_id=(SELECT id FROM race WHERE race='-')", some),
        T("superhero.superhero_name", "行含义", "有重名（{0} 个名字对应多人）",
          "SELECT count(*) FROM (SELECT 1 FROM superhero GROUP BY superhero_name HAVING count(*)>1)", some),
        T("superhero.full_name", "缺失值写法", "缺失有两种：NULL 和 '-'（{0} 行）",
          "SELECT sum(full_name='-') FROM superhero", some),
        T("superhero.height_cm|superhero.weight_kg", "缺失值写法", "0（{0} 行）也表示缺失，求平均、最小要排除",
          "SELECT sum({c}=0) FROM superhero", some),
        L("superhero.weight_kg", "数据异常", "最大 90000000（Godzilla），会拉高平均值", "SELECT max(weight_kg) FROM superhero", some),
    ],
    "thrombosis_prediction": [
        T("Examination.ID", "外键值对不上", "{0} 个非空 ID 中有 {1} 个在 Patient 查不到，内连接只剩 {2} 行",
          "SELECT count(ID),sum(ID NOT IN (SELECT ID FROM Patient)),sum(ID IN (SELECT ID FROM Patient)) FROM Examination",
          lambda r: r[0] == r[1] + r[2], mute=("orphan",)),
        T("Examination.ANA Pattern", "取值不统一", "逗号分隔多值且顺序不定（'P,S' 与 'S,P' 都有），另有 'p'、'P.S'；查单个用 LIKE",
          "SELECT sum({c}='S,P'),sum({c}='P,S'),sum({c}='p'),sum({c}='P.S') FROM Examination", lambda r: all(r)),
        T("Examination.Diagnosis|Patient.Diagnosis", "取值不统一", "可含多个诊断（如 'SLE, SJS'），查单病用 LIKE；短缩写会误配，'%RA%' 带出 Raynaud",
          "SELECT sum({c} LIKE '%,%'),sum({c} LIKE '%Raynaud%') FROM {t}", all),
        T("Examination.Diagnosis|Patient.Diagnosis", "同义列", "两表写法不同：Examination 用 'SjS'，Patient 用 'SJS'",
          "SELECT (SELECT sum(Diagnosis='SjS') FROM Examination),(SELECT sum(Diagnosis='SJS') FROM Patient)", lambda r: all(r)),
        L("Examination.Symptoms", "取值不统一", "有几行是乱码（如 öxìÌÉ），原字节无法还原",
          "SELECT count(*) FROM Examination WHERE Symptoms GLOB '*[^ -~]*'", some),
        F("Examination.Thrombosis", "错别字", "2 与 3 之间漏换行",
          v="0: negative (no thrombosis); 1: positive (the most serious); 2: positive (severe); 3: positive (mild)"),
        T("Examination.Thrombosis", "写法提醒", "1 最重、3 最轻，数字大不代表更重"),
        L("Examination.ANA", "数据异常", "其余取值都是 4 的幂，唯独 4094 出现 1 次，疑为 4096 误录",
          "SELECT sum(ANA=4094),sum(ANA=4096) FROM Examination", some),
        L("Examination.aCL IgM", "数据异常", "极端值 187122，远高于其余值",
          "SELECT max({c}),(SELECT max({c}) FROM Examination WHERE {c}<187122) FROM Examination", some),
        L("Examination.aCL IgA", "数据异常", "极端值 48547，远高于其余值",
          "SELECT max({c}),(SELECT max({c}) FROM Examination WHERE {c}<48547) FROM Examination", some),
        F("Laboratory.Date", "说明错误", "官方注明 YYMMDD，数据是 YYYY-MM-DD", d="Date of the laboratory tests",
          sql="SELECT count(*),sum(date(Date)=Date) FROM Laboratory", ok=same),
        F("Laboratory.UA", "错别字", "两段之间漏空格", v="Normal range: N > 8.0 (Male); N > 6.5 (Female)"),
        T("Laboratory.UA", "说明错误", "官方正常范围疑似写反：男 {0}%、女 {1}% 的值都低于该界限",
          "SELECT CAST(100.0*sum(SEX='M' AND UA<8.0)/sum(SEX='M') AS INT),CAST(100.0*sum(SEX='F' AND UA<6.5)/sum(SEX='F') AS INT) "
          "FROM Laboratory JOIN Patient USING(ID) WHERE UA IS NOT NULL", lambda r: min(r) >= 90,
          raw="官方：Normal range: N > 8.0 (Male) N > 6.5 (Female)", ask=True),
        S("Laboratory.ALP", "alkaliphophatase", "alkaline phosphatase", "拼写", "d"),
        S("Laboratory.HCT", "Hematoclit", "Hematocrit", "拼写", "d"),
        S("Laboratory.RA", "Rhuematoid", "Rheumatoid", "拼写", "d"),
        L("Laboratory.CPK", "错别字", "官方写 creatinine phosphokinase，CPK 通常指 creatine；库内无法证实", new="保留官方原文，只登记"),
        T("Laboratory.FG", "说明错误", "{0} 个值全在 {1}–{2}，没有一个落在官方正常范围",
          "SELECT count(FG),min(FG),max(FG),sum(FG>150 AND FG<450) FROM Laboratory", lambda r: r[3] == 0),
        T("Laboratory.APTT", "说明错误", "{0} 个值全在 {1}–{2}，没有一个落在官方正常范围",
          "SELECT count(APTT),min(APTT),max(APTT),sum(APTT<45) FROM Laboratory", lambda r: r[3] == 0),
        L("Laboratory.PIC", "数据异常", "FG 的值像 APTT（秒）、PIC 的值像 FG（150–450 内占大半），疑似从 APTT 起整体错一列；"
          "库内没有其他证据可以坐实",
          "SELECT sum(PIC>150 AND PIC<450),count(PIC),min(PIC),max(PIC) FROM Laboratory", lambda r: r[0] > r[1] / 2),
        T("Laboratory.U-PRO", "数字存文本", "文本，混有 '-'、'TR'、'>=300'；CAST 后它们都变成 0",
          "SELECT sum({c} IN ('-','TR','>=300')),sum(CAST({c} AS REAL)=0 AND {c} IN ('-','TR','>=300')) FROM Laboratory", same),
        T("Laboratory.CRP", "数字存文本", "文本，混有 '-'、'+'、'2+'、'<0.3'；CAST 后 '+' 也变成 0，会被误当正常",
          "SELECT sum(CRP='+'),sum(CRP='+' AND CAST(CRP AS REAL)<1) FROM Laboratory", same),
        T("Laboratory.RF", "数字存文本", "文本，{0} 行形如 '<20.5'，CAST 后变成 0",
          "SELECT sum(RF LIKE '<%'),sum(RF LIKE '<%' AND CAST(RF AS REAL)=0) FROM Laboratory", same),
        T("Laboratory.RNP|Laboratory.SM|Laboratory.SC170|Laboratory.SSA|Laboratory.SSB", "说明错误",
          "数据用 'negative'、'0' 和数字，没有官方说的 '-'、'+-'",
          "SELECT sum({c} IN ('-','+-')),0,sum({c}='negative'),sum({c}='0') FROM Laboratory",
          lambda r: r[0] == 0 and r[2] and r[3], raw="官方：Normal range: N= -, +-"),
        T("Laboratory.CENTROMEA", "说明错误", "数据只有 'negative'、'0'，没有官方说的 '-'、'+-'",
          "SELECT count(CENTROMEA),sum(CENTROMEA IN ('negative','0')) FROM Laboratory", same,
          raw="官方：Normal range: N= -, +-"),
        L("Laboratory.RA", "数据异常", "1 行写成 7-，疑为 +- 误录", "SELECT sum(RA='7-') FROM Laboratory", some),
        L("Laboratory.PLT", "数据异常", "最大 5844，官方正常范围 100–400", "SELECT max(PLT) FROM Laboratory", some),
        F("Patient.Admission", "说明整理", "取值含义从 description 拆出，单独放 values",
          v="+: admitted to the hospital; -: followed at the outpatient clinic"),
        T("Patient.Admission", "取值不统一", "另有 {0} 行 ''、{1} 行 '+('",
          "SELECT sum(Admission=''),sum(Admission='+(') FROM Patient", lambda r: all(r), mute=("empty",)),
        T("Patient.Description", "写法提醒", "是首次登记日期，不是描述文字",
          "SELECT count(Description),sum(date(Description)=Description) FROM Patient", same),
        L("Patient.Diagnosis", "取值不统一", "有几行用不可见控制字符 0x1D 分隔诊断",
          "SELECT sum(instr(Diagnosis,char(29))>0) FROM Patient", some),
    ],
    "toxicology": [
        F("atom.atom_id", "说明错误", "从 molecule_id 行移来，说的是 atom_id 的编号方式",
          v="TRXXX_i represents ith atom of molecule TRXXX",
          sql="SELECT count(*),sum(atom_id LIKE molecule_id||'\\_%' ESCAPE '\\') FROM atom", ok=same),
        F("atom.molecule_id", "说明错误", "这句说的是 atom_id，移过去", v=""),
        T("atom.element", "编码对照", "小写；另有 si、cu、zn、y、k、b 共 {0} 行官方未列",
          "SELECT sum(element IN ('si','cu','zn','y','k','b')),sum(element<>lower(element)) FROM atom", lambda r: r[0] and r[1] == 0),
        F("bond.bond_type", "说明整理", "引号有弯有直，统一去掉", v="-: single bond; =: double bond; #: triple bond"),
        T("connected.atom_id|connected.atom_id2", "行含义", "每条键正反各存一行，数键要按 bond_id 去重",
          "SELECT count(*),2*count(DISTINCT bond_id) FROM connected", same),
        T("connected.bond_id", "行含义", "每个 bond_id 出现两次（正反各一行）",
          "SELECT count(*),2*count(DISTINCT bond_id) FROM connected", same),
        F("molecule.molecule_id", "说明错误", "这句说的是 label 的取值，移过去", v=""),
        F("molecule.label", "说明错误", "从 molecule_id 行移来；原文 this molecule is not / compound carcinogenic 语序有误",
          v="+: this molecule / compound is carcinogenic; -: this molecule / compound is not carcinogenic",
          sql="SELECT count(*),sum(label IN ('+','-')) FROM molecule", ok=same),
    ],
}

# 取值超过 12 种的分类列，把实际取值（按出现次数）写进 values，300 字符放不下就截到放得下。
# 值是分隔符：逗号分隔的多值列先拆开再数。
ENUM = {
    "california_schools": {"frpm.Low Grade": None, "frpm.High Grade": None, "frpm.School Type": None,
                           "schools.SOCType": None, "schools.EdOpsName": None},
    "card_games": {"cards.layout": None, "cards.types": ",", "cards.promoTypes": ",", "cards.frameEffects": ",",
                   "legalities.format": None, "sets.type": None, "foreign_data.language": None},
    "formula_1": {"circuits.country": None, "constructors.nationality": None, "drivers.nationality": None},
    "superhero": {"colour.colour": None, "publisher.publisher_name": None, "race.race": None},
    "thrombosis_prediction": {"Examination.ANA Pattern": None, "Laboratory.U-PRO": None},
}

FLAGS = ("hasAlternativeDeckLimit hasContentWarning hasFoil hasNonFoil isAlternative isFullArt isOnlineOnly isOversized "
         "isPromo isReprint isStarter isStorySpotlight isTextless").split()
CLASSES = {"buildUpPlaySpeedClass": "Slow Balanced Fast", "buildUpPlayDribblingClass": "Little Normal Lots",
           "buildUpPlayPassingClass": "Short Mixed Long", "chanceCreationPassingClass": "Safe Normal Risky",
           "chanceCreationCrossingClass": "Little Normal Lots", "chanceCreationShootingClass": "Little Normal Lots",
           "defencePressureClass": "Deep Medium High", "defenceAggressionClass": "Contain Press Double",
           "defenceTeamWidthClass": "Narrow Normal Wide"}
# 官方说明里列出的编码（逐个核对过都出现在原文里），用来和真实取值互查
CODES = {
    "california_schools": {
        "frpm.Charter School (Y/N)": "0 1", "schools.StatusType": "Active Closed Merged Pending", "schools.Charter": "1 0",
        "schools.FundingType": ["Not in CS (California School) funding model", "Locally funded", "Directly funded"],
        "schools.DOC": "00 02 03 31 34 52 54 56 98",
        "schools.SOC": "08 09 11 13 14 15 31 60 61 62 63 64 65 66 67 68 69 70 98",
        "schools.EdOpsCode": "ALTSOC COMM COMMDAY CON JUV OPP YTH SSS SPEC TRAD ROP HOMHOS SPECON",
        "schools.EILCode": "A ELEM ELEMHIGH HS INTMIDJR PS UG", "schools.Virtual": "F V C N P", "schools.Magnet": "1 0"},
    "card_games": {
        "cards.availability": "arena dreamcast mtgo paper shandalar", "cards.borderColor": "black borderless gold silver white",
        "cards.frameEffects": "colorshifted companion compasslanddfc devoid draft etched extendedart fullart inverted legendary "
                              "lesson miracle mooneldrazidfc nyxtouched originpwdfc showcase snow sunmoondfc textless tombstone "
                              "waxingandwaningmoondfc",
        "cards.frameVersion": "1993 1997 2003 2015 future",
        "cards.promoTypes": "arenaleague boosterfun boxtopper brawldeck bundle buyabox convention datestamped draculaseries "
                            "draftweekend duels event fnm gameday gateway giftbox gilded godzillaseries instore intropack jpwalker "
                            "judgegift league mediainsert neonink openhouse planeswalkerstamped playerrewards playpromo "
                            "premiereshop prerelease promopack release setpromo stamped textured themepack thick tourney "
                            "wizardsplaynetwork",
        **{f"cards.{c}": "0 1" for c in FLAGS}, "legalities.status": "legal banned restricted",
        "sets.type": "alchemy archenemy arsenal box commander core draft_innovation duel_deck expansion from_the_vault funny "
                     "masterpiece masters memorabilia planechase premium_deck promo spellbook starter token treasure_chest vanguard"},
    "european_football_2": {
        "Player_Attributes.preferred_foot": "right left", "Player_Attributes.attacking_work_rate": "high medium low",
        "Player_Attributes.defensive_work_rate": "high medium low",
        **{f"Team_Attributes.{c}": v for c, v in CLASSES.items()},
        "Team_Attributes.buildUpPlayPositioningClass": ["Organised", "Free Form"],
        "Team_Attributes.chanceCreationPositioningClass": ["Organised", "Free Form"],
        "Team_Attributes.defenceDefenderLineClass": ["Cover", "Offside Trap"]},
    "financial": {
        "account.frequency": ["POPLATEK MESICNE", "POPLATEK TYDNE", "POPLATEK PO OBRATU"], "card.type": "junior classic gold",
        "client.gender": "F M", "disp.type": "OWNER USER DISPONENT", "loan.status": "A B C D",
        "order.k_symbol": "POJISTNE SIPO LEASING UVER", "trans.type": "PRIJEM VYDAJ",
        "trans.operation": ["VYBER KARTOU", "VKLAD", "PREVOD Z UCTU", "VYBER", "PREVOD NA UCET"],
        "trans.k_symbol": ["POJISTNE", "SLUZBY", "UROK", "SANKC. UROK", "SIPO", "DUCHOD", "UVER"]},
    "student_club": {"budget.event_status": "Closed Open Planning", "event.status": "Open Closed Planning",
                     "expense.approved": "true false", "zip_code.type": ["Standard", "PO Box", "Unique"]},
    "superhero": {"alignment.alignment": "Good Neutral Bad"},
    "thrombosis_prediction": {
        "Examination.KCT": "+ -", "Examination.RVVT": "+ -", "Examination.LAC": "+ -", "Examination.Thrombosis": "0 1 2 3",
        "Patient.SEX": "F M", "Patient.Admission": "+ -",
        **{f"Laboratory.{c}": "- +-" for c in ("CRP", "RA", "RNP", "SM", "SC170", "SSA", "SSB", "CENTROMEA")}},
    "toxicology": {"atom.element": "cl c h o s n p na br f i sn pb te ca", "bond.bond_type": "- = #"},
}
MULTI = {"cards.availability", "cards.frameEffects", "cards.promoTypes"}

# 是编码列，但官方没有给出含义
UNDOCUMENTED = {
    "card_games": ["cards.colors", "cards.colorIdentity", "cards.colorIndicator", "cards.duelDeck"],
    "codebase_community": ["postHistory.PostHistoryTypeId", "postLinks.LinkTypeId", "votes.VoteTypeId"],
    "debit_card_specializing": ["customers.Segment", "gasstations.Country"],
    "formula_1": ["constructorResults.status"],
    "california_schools": ["frpm.IRC", "frpm.NSLP Provision Status"],
    "financial": ["district.A9"],
}
# 数据能证明、但库里没有声明的外键
UNDECLARED = {
    "card_games": [("cards", "setCode", "sets", "code"), ("sets", "parentCode", "sets", "code")],
    "codebase_community": [("posts", "AcceptedAnswerId", "posts", "Id"), ("tags", "WikiPostId", "posts", "Id")],
    "debit_card_specializing": [("transactions_1k", "CustomerID", "customers", "CustomerID"),
                                ("transactions_1k", "GasStationID", "gasstations", "GasStationID"),
                                ("transactions_1k", "ProductID", "products", "ProductID")],
}
NATURAL_KEYS = {"formula_1.seasons.year", "formula_1.races.year", "student_club.zip_code.zip_code", "student_club.member.zip"}
FREE_TEXT = {"student_club.event.notes", "student_club.income.notes"}
KEEP_EXAMPLES = {"card_games.cards.printings", "codebase_community.postHistory.Comment"}
SKIP_EXAMPLES = {"financial.trans.account": {0}}
# 生成的文件会随仓库公开，真实的个人信息不写进去：邮箱类的列不给示例，台账里的邮箱只留域名。
# 学校第二、第三负责人的姓名取值很少，名和姓的示例放在一起能认出具体的人，也不给
EMAIL = re.compile(r"[\w.+-]+@([\w-]+\.)+[\w-]+")
EMAIL_USER = re.compile(r"[\w.+-]+(?=@[\w-]+\.)")
REAL_PEOPLE = {f"california_schools.schools.Adm{part}{n}" for part in ("FName", "LName") for n in "23"}

# ---------------------------------------------------------------- 取值概况

NUM = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
OPAQUE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(,.*)?|rec[0-9A-Za-z]{14}")
ID_LIKE = re.compile(r"(id|code|cds|number|num|zip|ext|soc|doc|dist|ncesschool)$", re.I)
DATE_FORMATS = [
    ("YYYY-MM-DD", re.compile(r"\d{4}-\d\d-\d\d")), ("YYYY-MM-DD 00:00:00", re.compile(r"\d{4}-\d\d-\d\d 00:00:00")),
    ("YYYY-MM-DD HH:MM:SS.0", re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.0")),
    ("YYYY-MM-DDTHH:MM:SS", re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")), ("YYYYMM", re.compile(r"(19|20)\d\d(0[1-9]|1[0-2])")),
    ("YYYY/M/D", re.compile(r"\d{4}/\d\d?/\d\d?")), ("HH:MM:SS", re.compile(r"\d\d:\d\d:\d\d")),
]


def date_tip(fmt, numeric_affinity):
    year = "按年 strftime('%Y',列)='2012'（带引号），别直接比年份"  # strftime 得到文本，和整数 2012 比恒真
    if fmt == "YYYY-MM-DD":
        return f"文本 YYYY-MM-DD；{year}" if numeric_affinity else "文本 YYYY-MM-DD"
    if fmt == "YYYY-MM-DD HH:MM:SS.0":
        return f"文本 {fmt}；按天 date(列)='2012-08-24'，{year}"
    return {
        "YYYY-MM-DD 00:00:00": "文本，都带 ' 00:00:00'；按天查用 date(列)='2012-08-24'，直接等于日期查不到",
        "YYYY-MM-DDTHH:MM:SS": "文本 YYYY-MM-DDTHH:MM:SS；按天查用 date(列)，直接等于日期查不到",
        "YYYYMM": "6 位文本 YYYYMM（如 '201207'），取年用 substr(列,1,4)",
        "YYYY/M/D": "文本 YYYY/M/D，月日不补零（如 '2013/1/11'）；date()、strftime 得 NULL，直接排序会错",
        "HH:MM:SS": "文本 HH:MM:SS",
    }[fmt]


class Column:
    def __init__(self):
        self.counts, self.nulls, self.empty, self.long, self.maxlen, self.at_max = collections.Counter(), 0, 0, False, 0, 0


def profile(con, table, cols):
    """整表扫一遍。超长文本列只记空值数，不留内容。"""
    out = [Column() for _ in cols]
    cur = con.execute(f"SELECT {','.join(map(qi, cols))} FROM {qi(table)}")
    rows, first = 0, True
    while batch := cur.fetchmany(20000):
        rows += len(batch)
        for col, vals in zip(out, zip(*batch)):
            if first and any(isinstance(v, str) and len(v) > 500 for v in vals):
                col.long = True
            if col.long:
                col.nulls += vals.count(None)
                col.empty += vals.count("")
            else:
                col.counts.update(vals)
        first = False
    for col in out:
        if not col.long:
            col.nulls = col.counts.pop(None, 0)
            col.empty = col.counts.get("", 0)
            lens = [(len(v), n) for v, n in col.counts.items() if isinstance(v, str)]
            col.maxlen = max((x for x, _ in lens), default=0)
            col.at_max = sum(n for x, n in lens if x == col.maxlen)
    return rows, out


def shape(v):
    return re.sub(r"[a-z]+", "a", re.sub(r"[A-Z]+", "A", re.sub(r"\d", "9", v))) if isinstance(v, str) else ""


def pick_examples(col, key):
    """不超过 12 种列全；更多的取 3 个最常见的，次数相同时先取长相最普遍的、再按出现先后。"""
    vals = col.counts
    if len(vals) <= FEW:
        ranked = [v for v, _ in vals.most_common()]
        ok = [v for v in ranked if not (isinstance(v, str) and len(v) > EX_MAX)]
        return ok, len(ok) == len(ranked)
    common = collections.Counter(map(shape, vals)).most_common(1)[0]
    usual = common[0] if common[1] >= len(vals) / 2 else None
    skip = SKIP_EXAMPLES.get(key, ())
    ok = [(v, n) for v, n in vals.items()
          if v not in skip and not (isinstance(v, str) and (len(v) > EX_MAX or not v.strip()))]
    ok.sort(key=lambda x: (-x[1], usual is not None and shape(x[0]) != usual))
    return [v for v, _ in ok[:3]], False


def enum_text(counts, sep, limit):
    tally = collections.Counter()
    for v, n in counts.items():
        for part in (v.split(sep) if sep else [v]):
            if part.strip():
                tally[part.strip()] += n
    names = [v for v, _ in tally.most_common()]
    label = "Most common: " if len(set(tally.values())) > 1 else "Values include: "
    full = "All values: " + "; ".join(names)
    if len(full) <= limit:
        return full
    tail = f"; ... ({len(names)} values in total)"
    kept = []
    for v in names:
        if len(label + "; ".join(kept + [v]) + tail) > limit:
            break
        kept.append(v)
    return label + "; ".join(kept) + tail


# ---------------------------------------------------------------- 单库处理


class Ledger(list):
    def add(self, db, table, column, cat, raw, new, basis, status="已处理", sub=""):
        self.append(dict(库=db, 表=table, 列=column, 类别=cat, 原文=raw, 处理后=new, 依据=basis, 状态=status, _sub=sub))


def short(v, n=60):
    s = v if isinstance(v, str) else str(v)
    return s if len(s) <= n else s[:n] + "…"


def show(vals, n=6):
    return "、".join(repr(short(v, 30)) for v in vals[:n]) + ("" if len(vals) <= n else f" 等 {len(vals)} 种")


def run_db(job):
    db, raw_dir, spec, manifest, drop_contested = job
    t0 = time.time()
    folder = pathlib.Path(raw_dir) / db
    log = Ledger()
    for rel, want in (manifest or {}).items():  # 先确认输入就是登记过的那一份
        if rel.startswith(f"dev_databases/{db}/"):
            with open(folder.parent.parent / rel, "rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != want:
                    raise SystemExit(f"输入文件与登记的校验值不符：{rel}")

    # immutable=1：不加锁、不生成 -wal/-shm 旁路文件，原始目录不留痕迹
    con = sqlite3.connect(f"file:{(folder / (db + '.sqlite')).as_posix()}?mode=ro&immutable=1", uri=True)
    con.text_factory = lambda b: b.decode("utf-8", "replace")
    con.set_progress_handler(lambda: 1 if time.time() - t0 > DB_SECONDS else 0, 200000)
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    by_lower = {t.lower(): t for t in tables}
    info = {t: con.execute(f"PRAGMA table_info({qi(t)})").fetchall() for t in tables}
    all_cols = {f"{t}.{c[1]}" for t in tables for c in info[t]}

    # A. 结构对账 ------------------------------------------------------------
    jt = spec["table_names_original"]
    jcols = collections.defaultdict(list)
    for (ti, name), typ in zip(spec["column_names_original"], spec["column_types"]):
        if ti >= 0:
            jcols[jt[ti]].append((name, typ.lower()))
    if set(jt) != set(tables) or any([c[1] for c in info[t]] != [n for n, _ in jcols[t]] for t in tables):
        raise SystemExit(f"{db}: SQLite 与 dev_tables.json 的表或列不一致")
    if any(c[2].lower() != ty for t in tables for c, (_, ty) in zip(info[t], jcols[t])):
        raise SystemExit(f"{db}: SQLite 与 dev_tables.json 的列类型不一致")
    fks, seen = {}, collections.Counter()
    for t in tables:
        for f in con.execute(f"PRAGMA foreign_key_list({qi(t)})").fetchall():
            parent = by_lower[f[2].lower()]
            target = f[4] or [c[1] for c in info[parent] if c[5]][0]
            seen[(t, f[3])] += 1
            fks[(t, f[3])] = (parent, target)
            if f[4] is None:
                log.add(db, t, f[3], "外键声明", f"REFERENCES {f[2]}（没写目标列）", f"按主键理解为 {parent}.{target}",
                        "PRAGMA foreign_key_list", sub=f"implicit{seen[(t, f[3])]}")
    names = spec["column_names_original"]
    jfk = {(jt[names[a][0]], names[a][1]): (jt[names[b][0]], names[b][1]) for a, b in spec["foreign_keys"]}
    for k in sorted(set(fks) - set(jfk)):
        log.add(db, *k, "外键声明", "dev_tables.json 里没有这条外键", f"SQLite 声明指向 {fks[k][0]}.{fks[k][1]}",
                "SQLite 与 dev_tables.json 逐条比对；项目目录只读，未改", "只登记", "json")
    if any(jfk[k] != fks.get(k) for k in jfk):
        raise SystemExit(f"{db}: dev_tables.json 的外键与 SQLite 不一致")
    for t, c, pt, pc in UNDECLARED.get(db, []):
        fks[(t, c)] = (pt, pc)
    undeclared = {(t, c) for t, c, _, _ in UNDECLARED.get(db, [])}
    pk = {(t, c[1]) for t in tables for c in info[t] if c[5] and sum(1 for x in info[t] if x[5]) == 1
          and c[2].upper() == "INTEGER"}
    parents = {p: {r[0] for r in con.execute(f"SELECT {qi(p[1])} FROM {qi(p[0])}")} for p in set(fks.values())}

    # 官方 CSV --------------------------------------------------------------
    doc = {}
    files = {p.stem: p for p in (folder / "database_description").glob("*.csv")}
    if set(files) != set(tables):
        raise SystemExit(f"{db}: 说明文件与表不对应 {set(files) ^ set(tables)}")
    for t in tables:
        rows, enc, text = read_csv(files[t])
        f = files[t].name
        if enc != "utf-8":
            log.add(db, t, "", "文件编码", f"{f} 是 {enc}", "按该编码读入", "按字节检查", sub="enc")
        odd = sorted({ch for ch in text if "\x80" <= ch <= "\x9f"})
        if odd and enc != "cp1252":
            log.add(db, t, "", "文件编码", f"{f} 夹有控制字符 {' '.join(f'U+{ord(c):04X}' for c in odd)}",
                    "按 cp1252 还原成项目符号或引号", "0x93、0x94、0x95 在 cp1252 里正是这几个符号", sub="c1")
        if "\ufffd" in text:
            log.add(db, t, "", "文件编码", f"{f} 有 {text.count(chr(0xfffd))} 个已损坏字符 U+FFFD", "按项目符号处理",
                    "都在行首，后面接取值名，与其他文件的项目符号位置相同", sub="fffd")
        if any(len(r) > 5 for r in rows):
            log.add(db, t, "", "文件编码", f"{f} 多出没有表头的第 6 列", "忽略空格；有内容的见对应列", "表头第 6 格为空", sub="extra")
        if any(not r or not r[0].strip() for r in rows):
            log.add(db, t, "", "列名对不上", f"{f} 有一行空行", "忽略", "整行为空", sub="blank")
        cells = [x for r in rows[1:] for x in r[1:5]]
        dirty = sum(1 for x in cells if x != x.strip() or "\n" in x or "\xa0" in x)
        if dirty:
            log.add(db, t, "", "文件编码", f"{f} 有 {dirty} 个单元格含换行、首尾空格或不间断空格", "规整成单行", "逐格检查", sub="space")
        real = {c[1].strip().lower(): c for c in info[t]}
        for i, r in enumerate(rows[1:], 2):
            if not r or not r[0].strip():
                continue
            c = real.get(r[0].strip().lower())
            if c is None or (t, c[1]) in doc:
                raise SystemExit(f"{db}.{t}: 说明文件第 {i} 行 {r[0]!r} 对不上列或重复")
            if r[0] != c[1]:
                log.add(db, t, c[1], "列名对不上", repr(r[0]), repr(c[1]), f"{f} 第 {i} 行列名首尾多空格，去空格后唯一匹配")
            want = {"integer": "INTEGER", "text": "TEXT", "real": "REAL", "date": "DATE", "datetime": "DATETIME"}
            typ = r[3].strip().lower()
            if typ and want.get(typ) != c[2].upper():
                log.add(db, t, c[1], "类型标注不符", f"{f} 写 {r[3].strip()}", f"以 SQLite 为准：{c[2]}", f"{f} 第 {i} 行；PRAGMA table_info")
            if len(r) > 5 and r[5].strip():
                if r[4].strip():
                    raise SystemExit(f"{db}.{t}.{c[1]}: 第 5、6 列都有内容")
                log.add(db, t, c[1], "说明错误", f"取值说明写在第 6 列：{r[5].strip()}", "移回 value_description",
                        f"{f} 第 {i} 行，value_description 为空", sub="col6")
                r = r[:4] + [r[5]]
            doc[(t, c[1])] = (r + [""] * 5)[:5]
    if set(doc) != {(t, c[1]) for t in tables for c in info[t]}:
        raise SystemExit(f"{db}: 有列没有对应的说明行")

    # B. 自动清洗说明 ----------------------------------------------------------
    notes = {t: {c[1]: dict(description="", values="", examples=[], complete=False, note="") for c in info[t]} for t in tables}
    origin = {}
    fixed = {(r["key"], f) for r in RULES[db] if r["kind"] == "fix" for f in "dv" if r[f] is not None
             and not (r["ask"] and drop_contested)}
    fixed = {(k, f) for ks, f in fixed for k in ks.split("|")}
    for (t, c), (_, name, desc, _, vals) in doc.items():
        key = f"{t}.{c}"
        n1, d1, v1 = one_line(name), one_line(desc), many_lines(vals)
        d = d1 if squash(d1) != squash(c) else ""
        origin[key] = "原文"
        if not d:
            d = n1 if squash(n1) != squash(c) else ""
            origin[key] = "取自展开列名" if d else "留空"
        if not d and (key, "d") not in fixed:
            why = "官方为空" if not d1 else "官方只重复了列名"
            log.add(db, t, c, "说明缺失", desc.strip(), "", why, "只登记")
        if (key, "v") not in fixed and v1:
            new = v1
            if USELESS.match(v1):
                new, why = "", "这是标注者的看法，不解释取值"
            elif squash(v1) in {squash(x) for x in (d1, n1, c)}:
                new, why = "", "与 description 重复"
            elif FORMAT_ONLY.match(v1):
                new, why = FORMAT_ONLY.sub("", v1), "只是日期格式示例，格式按真实数据写进提示"
            if new != v1:
                log.add(db, t, c, "说明整理", vals.strip(), new, why, sub="auto")
            v1 = new
        notes[t][c].update(description=d, values=v1)

    # 人工对照表 --------------------------------------------------------------
    tips, mute = collections.defaultdict(list), collections.defaultdict(set)
    for r in RULES[db]:
        for key in r["key"].split("|"):
            if key not in all_cols:
                raise SystemExit(f"{db}: 对照表里的 {key} 不存在")
            t, c = key.split(".", 1)
            if r["kind"] == "typo":
                field = "values" if r["field"] == "v" else "description"
                old = notes[t][c][field]
                if r["wrong"] not in old:
                    raise SystemExit(f"{db}.{key}: 找不到错别字 {r['wrong']!r}")
                notes[t][c][field] = old.replace(r["wrong"], r["right"])
                origin[key] = "改写" if field == "description" else origin[key]
                log.add(db, t, c, "错别字", r["wrong"], r["right"], r["why"], sub=field)
                continue
            basis, row = r.get("why", ""), None
            if r["sql"]:
                sql = r["sql"].replace("{t}", qi(t)).replace("{c}", qi(c))
                row = con.execute(sql).fetchone()
                if r["ok"] and not r["ok"](row):
                    raise SystemExit(f"{db}.{key}: 依据不成立 {row} ← {sql}")
                basis += ("；" if basis else "") + f"实测 {', '.join(map(str, row))} ← {' '.join(sql.split())}"
            status = "要用户定" if r["ask"] else "只登记" if r["kind"] == "log" else "已处理"
            if r["kind"] == "log":
                log.add(db, t, c, r["cat"], r["raw"], r["new"], basis, status, "log" + r["raw"][:12])
                continue
            if r["ask"] and drop_contested:
                continue
            if r["kind"] == "fix":
                for f, field, i in (("d", "description", 2), ("v", "values", 4)):
                    if r[f] is not None:
                        old = doc[(t, c)][i].strip() or (doc[(t, c)][1].strip() if f == "d" else "")
                        notes[t][c][field] = r[f]
                        if f == "d":
                            origin[key] = "改写" if r[f] else "留空"
                        done = r[f] or "删去"
                        if r["tip"] and f == ("d" if r["d"] is not None else "v"):
                            tips[key].append(r["tip"].format(*(row or ())))
                            done += "；写入提示：" + tips[key][-1]
                        log.add(db, t, c, r["cat"], old, done, basis, status, "fix" + f)
            else:
                text = r["tip"].format(*(row or ()))
                tips[key].append(text)
                mute[key] |= set(r["mute"])
                sample = r["raw"] or doc[(t, c)][4].strip() or doc[(t, c)][2].strip()
                log.add(db, t, c, r["cat"], sample, "写入提示：" + text, basis or "列名与取值见 SQLite", status, "tip" + r["tip"][:12])

    # C. 取值概况 -------------------------------------------------------------
    stats = collections.Counter()
    for t in tables:
        cols = [c[1] for c in info[t]]
        rows, profs = profile(con, t, cols)
        for ci, p in zip(info[t], profs):
            c, decl = ci[1], ci[2].upper()
            key, full, item = f"{t}.{c}", f"{db}.{t}.{c}", notes[t][ci[1]]
            vals = p.counts
            texts = [v for v in vals if isinstance(v, str)]
            filled = [v for v in texts if v.strip()]
            auto = []

            def tip(kind, text, *entry):
                """自动提示和对应的台账行；人工条目已经说过的（mute）两边都不再重复。"""
                if kind not in mute[key]:
                    auto.append(text)
                    if entry:
                        log.add(db, t, c, *entry)

            # 示例
            link = fks.get((t, c))
            is_id = full not in NATURAL_KEYS and ((t, c) in pk or (link and (decl == "INTEGER"))
                                                  or (filled and all(OPAQUE.fullmatch(v) for v in filled[:200])))
            free = p.long or full in FREE_TEXT or (
                full not in KEEP_EXAMPLES and len(filled) > 50 and
                (sum(map(len, filled)) / len(filled) > 40 or sum(v.startswith("http") for v in filled) > 0.8 * len(filled)))
            if not vals and not p.long:
                item["examples"], item["complete"] = [], True
                stats["整列为空"] += 1
            elif is_id:
                stats["不透明编号，不给"] += 1
            elif free:
                stats["自由长文本，不给"] += 1
            elif full in REAL_PEOPLE or 2 * sum(bool(EMAIL.fullmatch(v.strip())) for v in filled) > len(filled):
                stats["个人信息，不给"] += 1
            else:
                item["examples"], item["complete"] = pick_examples(p, full)
                stats["已列全" if item["complete"] else "3 个常见值"] += 1

            # 自动提示
            if not vals and not p.long:
                tip("null", "整列都是 NULL", "缺失值写法", f"{rows} 行全为 NULL", "写入提示", "整表统计", "已处理", "allnull")
            fmt = next((n for n, rx in DATE_FORMATS if filled and sum(bool(rx.fullmatch(v)) for v in filled) >= 0.99 * len(filled)), None)
            if fmt:
                text = date_tip(fmt, decl in ("DATE", "DATETIME"))
                tip("date", text, "日期格式", doc[(t, c)][4].strip() or doc[(t, c)][2].strip(), "写入提示：" + text,
                    f"{decl} 列，取值都是 {fmt} 文本，如 {filled[0]!r}", "已处理", "fmt")
            if link:
                orphans = {v: n for v, n in vals.items() if v not in parents[link]}
                target = f"{link[0]}.{link[1]}"
                if (t, c) in undeclared:
                    if sum(orphans.values()) > 0.01 * sum(vals.values()):
                        raise SystemExit(f"{full}: 未声明外键的命中率不足 99%")
                    tip("fk", f"对应 {target}（库里没声明外键）", "外键声明", "没有声明外键", f"写入提示：对应 {target}",
                        f"{len(vals)} 种取值中 {len(vals) - len(orphans)} 种在 {target} 里", "已处理", "undeclared")
                if orphans:
                    n = sum(orphans.values())
                    text = f"{n} 行在 {target} 查不到，内连接会丢"
                    tip("orphan", text, "外键值对不上", f"{n} 行、{len(orphans)} 种取值，如 {show(list(orphans), 3)}",
                        "写入提示：" + text, f"逐值比对 {target}", "已处理", "orphan")
            if p.empty:
                tip("empty", f"{p.empty} 行是空字符串 ''", "缺失值写法", f"{p.empty} 行是空字符串，{p.nulls} 行是 NULL", "写入提示",
                    "整表统计", "已处理", "empty")
            padded = sum(n for v, n in vals.items() if isinstance(v, str) and v != v.strip())
            if padded and not free:
                tip("ws", f"{padded} 行首尾有空格", "取值不统一",
                    f"{padded} 行首尾有空格，如 {next(v for v in texts if v != v.strip())!r}", "写入提示", "整表统计", "已处理", "ws")
            digits = [v for v in filled if v.isdigit()]
            zero = [v for v in digits if len(v) > 1 and v[0] == "0"]
            if zero and len(digits) >= 0.95 * len(filled) and not free:
                sample = max(zero, key=lambda v: vals[v])
                tip("zero", f"文本，带前导 0（如 '{sample}'）", "数字存文本", f"带前导 0 的编码，如 {sample!r}", "写入提示", "整表统计",
                    "已处理", "zero")
            elif filled and not fmt and not is_id and not ID_LIKE.search(c) and all(NUM.fullmatch(v) for v in filled):
                tip("num", "数字存成文本，排序、比大小要 CAST", "数字存文本", f"全部是数字文本，如 {show(filled, 3)}", "写入提示",
                    "整表统计", "已处理", "num")
            if p.maxlen == 255 and p.at_max >= 4:
                tip("cut", f"{p.at_max} 行截断在 255 字符", "截断", f"{p.at_max} 行恰好 255 字符，且没有更长的", "写入提示", "整表统计",
                    "已处理", "cut")
            if p.nulls and (vals or p.long):
                share, left = p.nulls / rows, rows - p.nulls
                tip("null", f"只有 {left} 行有值" if left < 100 and share > 0.9 else f"NULL {p.nulls} 行" if p.nulls < 50
                    else f"NULL {share:.1%}" if share < 0.01 or share > 0.99 else f"NULL {share:.0%}")
            if re.fullmatch(r"\w+-\w+", c):
                tip("quote", "列名要加引号，否则当成减法")
            if not free and not is_id and 1 < len(filled) <= 20000:
                groups = collections.defaultdict(list)
                for v in filled:
                    groups[re.sub(r"\s+", " ", v.strip().casefold())].append(v)
                dup = [g for g in groups.values() if len(g) > 1]
                if dup:
                    g = max(dup, key=lambda g: sorted(vals[v] for v in g)[-2])
                    log.add(db, t, c, "取值不统一", f"{len(dup)} 组只差大小写或空格，如 {show(g)}", "保留原值，只登记", "整表统计", "只登记", "case")

            # 编码互查
            codes = CODES.get(db, {}).get(key)
            if codes:
                codes = codes.split() if isinstance(codes, str) else codes
                said = base(doc[(t, c)][4] + "\n" + doc[(t, c)][2])
                absent = [x for x in codes if x not in said]
                if absent:
                    raise SystemExit(f"{full}: 官方原文里没有编码 {absent}")
                have = collections.Counter()
                for v, n in vals.items():
                    for part in (v.split(",") if key in MULTI else [v]):
                        have[str(part)] += n
                only_doc = [x for x in codes if x not in have]
                only_data = [x for x in have if x not in codes and x.strip()]
                case = [(x, y) for x in only_doc for y in only_data if x.casefold() == y.casefold()]
                if case:
                    log.add(db, t, c, "编码对照", "官方写 " + "、".join(x for x, _ in case), "数据写 " + "、".join(y for _, y in case),
                            "只差大小写", "只登记", "codecase")
                    only_doc = [x for x in only_doc if x not in dict(case)]
                    only_data = [y for y in only_data if y not in {b for _, b in case}]
                if only_doc:
                    log.add(db, t, c, "编码对照", "官方列出：" + "、".join(only_doc), "数据里没有", "逐值比对（区分大小写）",
                            "只登记", "doc")
                if only_data and len(have) <= 100:
                    log.add(db, t, c, "编码对照", f"数据里有 {sum(have[x] for x in only_data)} 行：{show(only_data, 30)}", "官方未说明",
                            "逐值比对（区分大小写）", "只登记", "data")
            if key in UNDOCUMENTED.get(db, []):
                top = [v for v, _ in vals.most_common(12)]
                log.add(db, t, c, "编码对照", f"编码列，取值 {show(top, 12)}", "官方没有给含义，不猜", "官方 CSV 该行无取值解释", "只登记", "undoc")
            if key in ENUM.get(db, {}):
                keep = "" if key in CODES.get(db, {}) else item["values"]
                text = enum_text(vals, ENUM[db][key], VAL_MAX - (len(keep) + 2 if keep else 0))
                item["values"] = f"{keep}; {text}" if keep else text
                log.add(db, t, c, "说明整理", f"{len(vals)} 种取值，examples 只放 3 个", "values 里补上实际取值", "整表统计，按出现次数排", sub="enum")

            # 拼提示：人工在前，自动按重要性跟上，放不下就从后面舍
            parts = tips[key] + auto
            while len("；".join(parts)) > NOTE_MAX and len(parts) > len(tips[key]):
                parts.pop()
            item["note"] = "；".join(parts)
            stats[f"说明{origin[key]}"] += 1
            stats["有提示" if item["note"] else "无提示"] += 1
            stats["列"] += 1
            for field, limit in (("description", DESC_MAX), ("values", VAL_MAX), ("note", NOTE_MAX)):
                s = item[field]
                if len(s) > limit or s != s.strip() or re.search(r"[\x00-\x1f\x7f-\x9f\ufffd]", s):
                    raise SystemExit(f"{full}: {field} 超长或含控制字符（{len(s)}）{s!r}")
            if any(isinstance(v, str) and len(v) > EX_MAX for v in item["examples"]):
                raise SystemExit(f"{full}: 示例超长")
    for t in tables:  # 带空格的列名一看便知，按表记一行；T-BIL 这类会被当成减法的才逐列提示
        odd = [c[1] for c in info[t] if not re.fullmatch(r"\w+", c[1])]
        if odd:
            log.add(db, t, "", "写法提醒", f"{len(odd)} 个列名含空格或符号，如 {show(odd, 3)}", "SQL 里要加引号", "不加引号就报错", "只登记", "quote")
        try:
            con.execute(f"SELECT 1 FROM {t} LIMIT 0")
        except sqlite3.OperationalError as e:
            log.add(db, t, "", "写法提醒", t, f'表名要写成 "{t}"', f"不加引号报错：{e}", sub="table")
    con.close()
    stats["表"] = len(tables)
    return db, notes, list(log), stats, time.time() - t0


# ---------------------------------------------------------------- 汇总输出


def one_column_per_line(notes):
    """每列占一行，改动一眼就能看出来。"""
    text = lambda value: json.dumps(value, ensure_ascii=False)  # noqa: E731
    return "{\n" + ",\n".join(
        f" {text(db)}: {{\n" + ",\n".join(
            f"  {text(table)}: {{\n" + ",\n".join(f"   {text(column)}: {text(note)}" for column, note in columns.items()) + "\n  }"
            for table, columns in tables.items()) + "\n }"
        for db, tables in notes.items()) + "\n}\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    data = pathlib.Path(__file__).resolve().parent.parent / "data" / "bird"
    ap.add_argument("--raw", default=data / "dev_databases", help="业务库目录")
    ap.add_argument("--tables", default=data / "dev_tables.json", help="表结构定义")
    ap.add_argument("--out", default=data, help="输出目录")
    ap.add_argument("--manifest", help="列出原始文件 SHA-256 的 JSON，给了就先核对")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--drop-contested", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time()
    spec = {d["db_id"]: d for d in json.loads(pathlib.Path(a.tables).read_text(encoding="utf-8"))}
    dbs = sorted(p.name for p in pathlib.Path(a.raw).iterdir() if p.is_dir())
    if dbs != sorted(spec) or dbs != sorted(RULES):
        raise SystemExit("库的清单不一致")
    manifest = None
    if a.manifest:
        manifest = {x["path"]: x["sha256"] for x in json.loads(pathlib.Path(a.manifest).read_text(encoding="utf-8"))}
    jobs = [(db, a.raw, spec[db], manifest, a.drop_contested) for db in dbs]
    with cf.ProcessPoolExecutor(a.workers) as pool:
        results = sorted(pool.map(run_db, jobs), key=lambda r: r[0])

    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    notes = {db: n for db, n, *_ in results}
    (out / "column_notes.json").write_bytes(one_column_per_line(notes).encode("utf-8"))

    issues, ids = [x for r in results for x in r[2]], set()
    for x in issues:
        h = hashlib.sha1("|".join((x["库"], x["表"], x["列"], x["类别"], x.pop("_sub"))).encode()).hexdigest()[:8]
        x["编号"] = f"{CATS[x['类别']]}-{h}"
        if x["编号"] in ids:
            raise SystemExit(f"编号重复：{x}")
        ids.add(x["编号"])
    head = ["编号", "库", "表", "列", "类别", "原文", "处理后", "依据", "状态"]
    order = {c: i for i, c in enumerate(CATS)}
    issues.sort(key=lambda x: (x["库"], x["表"], x["列"], order[x["类别"]], x["编号"]))
    buf = io.StringIO()
    w = csv.DictWriter(buf, head, lineterminator="\r\n")
    w.writeheader()
    for x in issues:  # 单元格内换行显式写成 \n；以公式符号开头的加单引号，免得被 Excel 当公式
        row = {k: re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "�", x[k].replace("\r\n", "\n")).replace("\n", "\\n") for k in head}
        row = {k: EMAIL_USER.sub("***", v) for k, v in row.items()}
        w.writerow({k: "'" + v if v[:1] in ("=", "+", "-", "@") else v for k, v in row.items()})
    (out / "column_notes_issues.csv").write_bytes(b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8"))

    total = sum((r[3] for r in results), collections.Counter())
    print(f"耗时 {time.time() - t0:.1f}s；最慢 {max((r[4], r[0]) for r in results)}")
    print("各库 表/列：", {r[0]: (r[3]["表"], r[3]["列"]) for r in results})
    print("合计：", dict(total))
    print("问题：", len(issues), dict(collections.Counter(x["状态"] for x in issues)))
    print("按类别：", dict(collections.Counter(x["类别"] for x in issues).most_common()))
    for f in ("column_notes.json", "column_notes_issues.csv"):
        b = (out / f).read_bytes()
        print(f, len(b), hashlib.sha256(b).hexdigest())


if __name__ == "__main__":
    main()
