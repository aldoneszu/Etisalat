"""
=====================================================================
  Etisalat Hekaya Bot — نسخة PythonAnywhere
=====================================================================
"""

import base64
import hashlib
import os
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime

import requests
from flask import Flask, request, jsonify, render_template

app = Flask(__name__)

# ====================== CONSTANTS ======================
BASE_URL = "https://mab.etisalat.com.eg:11003"
DEVICE_ID_OWNER = "b61c90c58c612671"
DEVICE_ID_CHILD = "a72d01d69d723782"
PLAN_PARENT_7 = "Hekaya_XRP_MIX_Parent_7"
PLAN_CHILD_1 = "Hekaya_XRP_MIX_Child_1"
PLAN_MINI_105 = "HARLEY_MINI_BUNDLE"

PLAN_DISPLAY = {
    "Hekaya_XRP_MIX_Parent_7": "حكاية 270",
    "Hekaya_XRP_MIX_Child_1": "خط إضافي (فرد)",
    "HARLEY_MINI_BUNDLE": "ميني حكاية 10.5 انترنت",
}

# ====================== SESSIONS ======================
sessions = {}
session_lock = threading.Lock()


def create_session():
    sid = uuid.uuid4().hex
    with session_lock:
        sessions[sid] = {
            "created": time.time(),
            "logs": [],
            "status": "idle",
            "result": None,
            "error": None,
            "started_at": None,
            "stage": "بدء التشغيل",
            "progress": 0,
        }
    return sid


def log_to_session(sid, msg, level="info"):
    with session_lock:
        if sid in sessions:
            sessions[sid]["logs"].append({
                "time": datetime.now().strftime("%H:%M:%S"),
                "msg": msg,
                "level": level,
            })
            if len(sessions[sid]["logs"]) > 300:
                sessions[sid]["logs"] = sessions[sid]["logs"][-300:]


def set_stage(sid, stage, progress):
    with session_lock:
        if sid in sessions:
            sessions[sid]["stage"] = stage
            sessions[sid]["progress"] = progress


# ====================== SUBSCRIBER ======================
class Subscriber:
    def __init__(self, role, label, device_id):
        self.role = role
        self.label = label
        self.device_id = device_id
        self.email = None
        self.password = None
        self.session = None
        self.headers = None
        self.dial = None


# ====================== BOT LOGIC ======================
class ActivationBot:
    def __init__(self, sid):
        self.sid = sid
        self.timeout = 20
        self.owner = Subscriber("owner", "الأونر", DEVICE_ID_OWNER)
        self.child = Subscriber("child", "الفرد", DEVICE_ID_CHILD)
        self.base_headers = {
            "applicationVersion": "2", "applicationName": "MAB",
            "Accept": "text/xml", "Language": "ar",
            "APP-BuildNumber": "10744", "APP-Version": "36.1.0",
            "OS-Type": "Android", "OS-Version": "16",
            "APP-STORE": "GOOGLE", "C-Type": "WIFI",
            "Is-Corporate": "false", "User-Agent": "okhttp/5.0.0-alpha.11",
            "Content-Type": "text/xml; charset=UTF-8",
        }

    def log(self, msg, level="info"):
        log_to_session(self.sid, msg, level)
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [{level.upper()}] {msg}")

    def stage(self, name, progress):
        set_stage(self.sid, name, progress)

    def _sign(self, url_path, device_id, body_xml=""):
        h = hashlib.sha256(f"{url_path}{device_id}".encode()).hexdigest()
        u = hashlib.sha256(url_path.encode()).hexdigest()
        b = hashlib.sha256(body_xml.encode()).hexdigest() if body_xml else ""
        return h, u, b

    def _parse_status(self, text):
        try:
            root = ET.fromstring(text)
            st = root.find(".//status")
            return st is not None and (st.text or "").strip().lower() == "true"
        except ET.ParseError:
            return False

    def login(self, sub, email, password):
        self.log(f"🔐 جاري تسجيل دخول {sub.label}...")
        sub.email = email
        sub.password = password
        for attempt in range(1, 6):
            try:
                session = requests.Session()
                headers = self.base_headers.copy()
                auth_b64 = base64.b64encode(f"{email}:{password}".encode()).decode()
                headers["Authorization"] = f"Basic {auth_b64}"
                login_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
                    f'<loginRequest><deviceId>{sub.device_id}</deviceId>'
                    '<firstLoginAttempt>true</firstLoginAttempt>'
                    '<modelType>CPH2737</modelType><osVersion>16</osVersion>'
                    f'<platform>Android</platform><udid>{sub.device_id}</udid></loginRequest>'
                )
                url_path = "/Saytar/rest/authentication/loginWithPlan"
                h, u, b = self._sign(url_path, sub.device_id, login_xml)
                headers.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
                res = session.post(BASE_URL + url_path, headers=headers, data=login_xml, timeout=self.timeout)
                if res.status_code == 200 and self._parse_status(res.text):
                    token = res.headers.get("auth")
                    if token:
                        headers["auth"] = f"Bearer {token}"
                        try:
                            root = ET.fromstring(res.text)
                            dial_elem = root.find(".//dial")
                            if dial_elem is not None and dial_elem.text:
                                sub.session = session
                                sub.headers = headers
                                sub.dial = dial_elem.text
                                self.log(f"✅ تم دخول {sub.label}: {sub.dial}", "success")
                                return True
                        except Exception:
                            pass
                self.log(f"⚠️ محاولة دخول {sub.label} {attempt}/5 فشلت", "warn")
            except Exception as e:
                self.log(f"⚠️ محاولة {attempt}/5 — خطأ: {e}", "warn")
            time.sleep(2)
        self.log(f"❌ فشل دخول {sub.label} بعد 5 محاولات", "error")
        return False

    def relogin(self, sub):
        return self.login(sub, sub.email, sub.password)

    def read_state(self, sub):
        xml_body = (
            "<dialAndLanguageRequest><segmentId>XRP</segmentId>"
            f"<subscriberNumber>{sub.dial}</subscriberNumber>"
            "<language>1</language><shortCode>ALFTL</shortCode>"
            "</dialAndLanguageRequest>"
        )
        encoded = urllib.parse.quote(xml_body)
        url_path = f"/Saytar/rest/servicemanagement/getGenericConsumptionsV2?requestParam={encoded}"
        h_copy = sub.headers.copy()
        h_sig, u_sig, _ = self._sign(url_path, sub.device_id, "")
        h_copy.update({"headerSignature": h_sig, "urlSignature": u_sig})
        try:
            res = sub.session.get(BASE_URL + url_path, headers=h_copy, timeout=self.timeout)
        except Exception as e:
            return None, f"network: {e}"
        if res.status_code in (401, 403):
            if self.relogin(sub):
                return self.read_state(sub)
            return None, "relogin_failed"
        if res.status_code != 200:
            return None, f"http {res.status_code}"
        try:
            root = ET.fromstring(res.text)
        except ET.ParseError as e:
            return None, f"xml: {e}"
        plan_elem = root.find(".//ratePlanConsumption/productId")
        plan = plan_elem.text if plan_elem is not None and plan_elem.text else "غير معروف"
        mix = 0
        found = False
        for cons in root.findall(".//newMeterConsumption/consumptionList/consumption"):
            ut = (cons.findtext("unitType") or "").upper()
            pi = (cons.findtext("productId") or "").upper()
            if "UNITS" in ut or "MIX" in ut or "XRP" in pi:
                try:
                    mix = int(cons.findtext("remainingValue", "0") or 0)
                    found = True
                    break
                except ValueError:
                    mix = 0
        if not found:
            mx = 0
            for cons in root.findall(".//newMeterConsumption/consumptionList/consumption"):
                try:
                    v = int(cons.findtext("remainingValue", "0") or 0)
                    if v > mx: mx = v
                except Exception:
                    pass
            mix = mx
        return {
            "plan": plan,
            "display": PLAN_DISPLAY.get(plan, plan),
            "mix": mix,
            "is_child_1": plan == PLAN_CHILD_1,
            "is_parent_7": plan == PLAN_PARENT_7,
        }, None

    def send_migrate_request(self, sub, product_name, plan_id=""):
        self.log(f"📤 تحويل {sub.label} إلى {PLAN_DISPLAY.get(product_name, product_name)}...")
        xml_body = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
            f'<migrateRequest><addonName></addonName><oMSRatePlan>true</oMSRatePlan>'
            f'<operation>FULL_MIGRATE</operation><productName>{product_name}</productName>'
            f'<ratePlanID>{plan_id}</ratePlanID>'
            f'<subscriberNumber>{sub.dial}</subscriberNumber></migrateRequest>'
        )
        url_path = "/Saytar/rest/HekayaPartial/migrate"
        h_copy = sub.headers.copy()
        h, u, b = self._sign(url_path, sub.device_id, xml_body)
        h_copy.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
        try:
            res = sub.session.post(BASE_URL + url_path, headers=h_copy, data=xml_body, timeout=self.timeout)
            success = res.status_code == 200 and self._parse_status(res.text)
            self.log(f"{'✅' if success else '❌'} ريكوست تحويل: {'نجح' if success else 'فشل'}",
                     "success" if success else "error")
            return success
        except Exception as e:
            self.log(f"❌ خطأ تحويل: {e}", "error")
            return False

    def send_mini_105_migrate(self, sub):
        self.log("📤 تحويل الفرد لميني 10.5...")
        xml_body = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
            '<submitOrderRequest>'
            f'<msisdn>{sub.dial}</msisdn>'
            '<operation>MIGRATE</operation>'
            '<parameters>'
            '<parameter><name>MI_QUOTA</name><value>300</value></parameter>'
            '<parameter><name>UNIT_QUOTA</name><value>60</value></parameter>'
            '<parameter><name>VALIDITY</name><value>7</value></parameter>'
            '<parameter><name>PRICE</name><value>10.5</value></parameter>'
            '<parameter><name>OFFER_ID</name><value>17537</value></parameter>'
            '</parameters>'
            '<productName>HARLEY_MINI_BUNDLE</productName>'
            '</submitOrderRequest>'
        )
        url_path = "/Saytar/rest/harleyPreset/migrate"
        h_copy = sub.headers.copy()
        h, u, b = self._sign(url_path, sub.device_id, xml_body)
        h_copy.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
        try:
            res = sub.session.post(BASE_URL + url_path, headers=h_copy, data=xml_body, timeout=self.timeout)
            success = res.status_code == 200 and self._parse_status(res.text)
            self.log(f"{'✅' if success else '❌'} ريكوست ميني 10.5: {'نجح' if success else 'فشل'}",
                     "success" if success else "error")
            return success
        except Exception as e:
            self.log(f"❌ خطأ ميني 10.5: {e}", "error")
            return False

    def add_child(self):
        self.log("👨‍👩‍👧 إضافة الفرد للعيلة...")
        owner_state, err = self.read_state(self.owner)
        if err:
            return False
        xml_body = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
            f'<addChildRequest>'
            f'<childNumber>{self.child.dial}</childNumber>'
            f'<childPercentage>0.10</childPercentage>'
            f'<productId>{owner_state["plan"]}</productId>'
            f'<subscriberNumber>{self.owner.dial}</subscriberNumber>'
            f'</addChildRequest>'
        )
        url_path = "/Saytar/rest/services/addChild"
        h_copy = self.owner.headers.copy()
        h, u, b = self._sign(url_path, self.owner.device_id, xml_body)
        h_copy.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
        try:
            res = self.owner.session.post(BASE_URL + url_path, headers=h_copy, data=xml_body, timeout=self.timeout)
            success = res.status_code == 200 and self._parse_status(res.text)
            self.log(f"{'✅' if success else '❌'} إضافة الفرد: {'نجح' if success else 'فشل'}",
                     "success" if success else "error")
            return success
        except Exception as e:
            self.log(f"❌ خطأ إضافة: {e}", "error")
            return False

    def run_cycle(self):
        self.stage("بدء الدورة", 3)
        self.log("🚀 بدء الدورة...")
        ost, err = self.read_state(self.owner)
        if err:
            self.log(f"❌ فشل قراءة الأونر: {err}", "error")
            return False, 0, 0
        owner_before = ost["mix"]
        self.log(f"💰 رصيد الأونر قبل: {owner_before:,}")

        self.stage("تحويل الفرد لـ 270", 10)
        cst, _ = self.read_state(self.child)
        if not cst["is_parent_7"]:
            self.send_migrate_request(self.child, PLAN_PARENT_7)
            time.sleep(3)
            self.send_migrate_request(self.child, PLAN_PARENT_7)
            self.log("⏳ مراقبة التحويل لـ 270...")
            last_plan = None
            for i in range(60):
                time.sleep(2)
                cst, _ = self.read_state(self.child)
                if cst and cst["is_parent_7"]:
                    self.log("✅ الفرد بقى 270", "success")
                    break
                if i % 5 == 0 and cst and cst["plan"] != last_plan:
                    self.log(f"⏳ الباقة الحالية: {cst['display']} (متبقي {60-i} محاولة)", "warn")
                    last_plan = cst["plan"]
            self.stage("تحويل الفرد لـ 270", 20)

        time.sleep(5)

        self.stage("تحويل ميني 10.5", 30)
        cst, _ = self.read_state(self.child)
        if cst["plan"] != PLAN_MINI_105:
            self.send_mini_105_migrate(self.child)
            for _ in range(4):
                time.sleep(1)
                self.read_state(self.child)
            self.send_mini_105_migrate(self.child)
            self.log("⏳ مراقبة التحويل لميني 10.5...")
            last_plan = None
            for i in range(60):
                time.sleep(2)
                cst, _ = self.read_state(self.child)
                if cst and cst["plan"] == PLAN_MINI_105:
                    self.log("✅ الفرد بقى ميني 10.5", "success")
                    break
                if i % 5 == 0 and cst and cst["plan"] != last_plan:
                    self.log(f"⏳ الباقة الحالية: {cst['display']} (متبقي {60-i} محاولة)", "warn")
                    last_plan = cst["plan"]
            self.stage("تحويل ميني 10.5", 40)

        time.sleep(5)

        self.stage("إضافة الفرد للعيلة", 45)
        if not self.add_child():
            return False, owner_before, owner_before

        self.stage("انتظار قبول الإضافة", 55)
        self.log("⏳ انتظار قبول الإضافة...")
        last_plan = None
        for i in range(150):
            time.sleep(2)
            cst, _ = self.read_state(self.child)
            if cst and cst["is_child_1"]:
                self.log("✅ تم قبول الإضافة", "success")
                break
            if i % 5 == 0 and cst and cst["plan"] != last_plan:
                self.log(f"⏳ لسه مستني... الباقة: {cst['display']} (متبقي {150-i} محاولة)", "warn")
                last_plan = cst["plan"]

        for i in range(2):
            self.read_state(self.child)
            time.sleep(3 if i == 0 else 2)

        time.sleep(3)

        self.stage("تحويل 270 بعد القبول", 70)
        self.send_migrate_request(self.child, PLAN_PARENT_7)
        time.sleep(4)

        for i in range(2):
            self.read_state(self.child)
            time.sleep(3 if i == 0 else 2)

        time.sleep(2)

        cst_check, _ = self.read_state(self.child)
        if cst_check and cst_check["mix"] > 0:
            self.log(f"✅ الفرد فيه ميكسات ({cst_check['mix']:,}) — ريكوست 270 تاني", "success")
            self.send_migrate_request(self.child, PLAN_PARENT_7)

        self.stage("انتظار 120 ثانية", 80)
        self.log("⏳ انتظار 120 ثانية (دقيقتين)...")
        for i in range(120):
            time.sleep(1)
            if i % 30 == 0 and i > 0:
                self.log(f"⏳ متبقي {120 - i} ثانية...")
                self.stage("انتظار 120 ثانية", 80 + int((i/120)*15))

        self.stage("قراءة النتيجة", 95)
        self.read_state(self.child)
        time.sleep(2)
        ost_final, _ = self.read_state(self.owner)
        owner_after = ost_final["mix"] if ost_final else 0
        self.log(f"💰 رصيد الأونر بعد: {owner_after:,}", "success")
        self.stage("اكتمل", 100)
        return True, owner_before, owner_after


# ====================== ROUTES ======================
@app.route("/")
def index():
    # هنا بنقوله يقرا ملف الـ HTML اللي في مجلد templates
    return render_template("index.html")


@app.route("/api/start", methods=["POST"])
def api_start():
    data = request.json or {}
    owner_email = data.get("owner_email", "").strip()
    owner_pass = data.get("owner_pass", "").strip()
    child_email = data.get("child_email", "").strip()
    child_pass = data.get("child_pass", "").strip()

    if not all([owner_email, owner_pass, child_email, child_pass]):
        return jsonify({"error": "كل الحقول مطلوبة"}), 400

    sid = create_session()
    sessions[sid]["status"] = "running"
    sessions[sid]["started_at"] = time.time()

    def worker():
        bot = ActivationBot(sid)
        try:
            set_stage(sid, "تسجيل دخول الأونر", 3)
            if not bot.login(bot.owner, owner_email, owner_pass):
                sessions[sid]["status"] = "failed"
                sessions[sid]["error"] = f"فشل دخول {bot.owner.label}"
                return
            set_stage(sid, "تسجيل دخول الفرد", 6)
            if not bot.login(bot.child, child_email, child_pass):
                sessions[sid]["status"] = "failed"
                sessions[sid]["error"] = f"فشل دخول {bot.child.label}"
                return
            if bot.owner.dial == bot.child.dial:
                bot.log("❌ رقم الأونر = رقم الفرد", "error")
                sessions[sid]["status"] = "failed"
                sessions[sid]["error"] = "رقم الأونر = رقم الفرد"
                return
            success, before, after = bot.run_cycle()
            sessions[sid]["status"] = "success" if success else "failed"
            sessions[sid]["result"] = {"before": before, "after": after, "success": success}
            if not success:
                sessions[sid]["error"] = "فشلت الدورة — راجع السجلات"
        except Exception as e:
            log_to_session(sid, f"❌ خطأ غير متوقع: {e}", "error")
            sessions[sid]["status"] = "failed"
            sessions[sid]["error"] = str(e)

    threading.Thread(target=worker, daemon=True).start()
    return jsonify({"session_id": sid})


@app.route("/api/status/<sid>", methods=["GET"])
def api_status(sid):
    with session_lock:
        if sid not in sessions:
            return jsonify({"error": "الجلسة مش موجودة"}), 404
        s = sessions[sid]
        return jsonify({
            "status": s["status"],
            "logs": s["logs"],
            "result": s["result"],
            "error": s["error"],
            "stage": s["stage"],
            "progress": s["progress"],
        })


@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({"ok": True, "time": datetime.now().isoformat()})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=Fals