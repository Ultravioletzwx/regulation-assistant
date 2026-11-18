"""Real-sample integration checks for the local MPDB workflow."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from pptx.util import Inches

test_directory = tempfile.TemporaryDirectory()
os.environ["REGULATION_DATA_DIR"] = test_directory.name
os.environ["REGULATION_LLM_ENDPOINT"] = ""

from backend.exports import workbook_locations
from backend.analysis import Clause, candidate, text_diff
from backend.main import SAMPLES, app, connection, read, sample_files, save
from backend.workbook_layout import versioned_workbook_targets

PHOTO_FIXTURE = Path(__file__).resolve().parents[1] / "docs" / "工况一览表_格式联调样例.xlsx"


class MpdbPilot(unittest.TestCase):
    def test_second_instance_cannot_reset_running_task(self):
        task_id = "instance-lock-check"
        with TestClient(app) as client:
            with connection() as db:
                save(db, {"id": task_id, "status": "running", "progress": "正在分析", "changes": []})
            with self.assertRaisesRegex(RuntimeError, "数据目录已被"):
                with TestClient(app):
                    self.fail("Second instance opened the same data directory")
            task = client.get("/api/tasks/" + task_id).json()
            self.assertEqual(task["status"], "running")
        with TestClient(app) as restarted:
            task = restarted.get("/api/tasks/" + task_id).json()
            self.assertEqual(task["status"], "failed")
            self.assertIn("上次运行中断", task["progress"])

    def test_flagged_numbering_change_stays_in_review_draft(self):
        with TestClient(app) as client:
            response = client.post("/api/sample")
            self.assertEqual(response.status_code, 201, response.text)
            task_url = "/api/tasks/" + response.json()["id"]
            task = client.get(task_url).json()
            changes = client.get(task_url + "/changes").json()
            item = next(c for c in changes if c["new"] and c["new"]["number"] == "D.3.1")
            self.assertEqual(item["kind"], "renumbered")
            payload = {key: item[key] for key in ("kind", "topic", "fields", "revision")}
            note = "联调：核对座椅调节规程的引用"
            payload.update(status="needs_edit", review_note=note)
            updated = client.patch(f"{task_url}/changes/{item['id']}", json=payload)
            self.assertEqual(updated.status_code, 200, updated.text)
            summary = client.get(task_url).json()
            self.assertEqual(summary["pending_focus"], task["pending_focus"] + 1)
            self.assertEqual(summary["needs_edit"], 1)
            self.assertEqual(summary["approved"], 0)
            draft = client.post(task_url + "/exports/brief")
            self.assertEqual(draft.status_code, 200)
            slides = Presentation(io.BytesIO(draft.content)).slides
            text = "\n".join(shape.text for shape in slides[1].shapes if shape.has_text_frame)
            self.assertIn(f"#{item['id']} · 需核验", text)
            self.assertIn(note, text)
            diff = client.post(task_url + "/exports/diff")
            self.assertEqual(diff.status_code, 200)
            workbook = load_workbook(io.BytesIO(diff.content), read_only=True)
            try:
                heading, *rows = list(workbook.active.values)
                saved = next(row for row in rows if row[0] == item["id"])
                self.assertEqual(saved[heading.index("变化类型")], "编号调整")
                self.assertEqual(saved[heading.index("审核状态")], "需核验")
                self.assertEqual(saved[heading.index("人工记录")], note)
            finally:
                workbook.close()
            self.assertEqual(client.post(task_url + "/exports/conditions").status_code, 422)

    def test_mpdb_requirement_explanations_follow_real_evidence(self):
        expected = {
            "D.3.3": ("每 3 次试验后改为每 4 次试验后", "标定台账"),
            "D.7.3.2.8": ("20 mm 调整为 10 mm", "1400 点调整为 5530 点"),
            "D.7.1.1": ("车辆传感器", "20 kHz", "旧版对应条款未列出"),
            "D.7.1.2": ("THOR 50th 假人传感器", "20 kHz", "旧版对应条款未列出"),
            "D.7.7": ("试验后，可以", "随后，按照", "执行顺序"),
            "D.7.9.1": ("≤400 N", "新版对应条款未保留该步骤", "完整车门章节"),
            "D.3.7.2": ("TD 003", "儿童约束系统", "附件正文"),
            "D.3.7.3": ("TD 003", "儿童约束系统", "附件正文"),
            "D.6.1": ("TD 012", "各分块刚度通道", "附件正文"),
            "D.7.4": ("TD 002", "假人空间位置测量", "附件正文"),
        }
        for fallback in (False, True):
            with self.subTest(fallback=fallback), ExitStack() as stack:
                if fallback:
                    stack.enter_context(patch("backend.analysis.subprocess.run", side_effect=FileNotFoundError))
                client = stack.enter_context(TestClient(app))
                trial = client.post("/api/sample").raise_for_status().json()
                base = f"/api/tasks/{trial['id']}"
                items = client.get(base + "/changes").raise_for_status().json()
                for number, fragments in expected.items():
                    item = next(row for row in items if (row["new"] or {}).get("number") == number)
                    self.assertEqual((item["kind"], item["status"], item["fields"]), ("modified", "pending", []))
                    self.assertTrue(item["old"] and item["new"])
                    for fragment in fragments:
                        self.assertIn(fragment, item["note"], number)
                grid = next(row for row in items if (row["new"] or {}).get("number") == "D.7.3.2.8")
                modified = Clause(**grid["new"])
                modified.text = "本条暂缺可读取的网格尺寸及测量点数。"
                sparse = candidate(Clause(**grid["old"]), modified, "条款号与主题")
                self.assertNotIn("5530", sparse["note"])
                self.assertNotIn("10 mm", sparse["note"])

    def test_one_click_mpdb_sample_attaches_labelled_workbook(self):
        fixture = PHOTO_FIXTURE.read_bytes()
        with TestClient(app) as client:
            info = client.get("/api/sample").raise_for_status().json()
            self.assertTrue(info["available"] and info["workbook_available"])
            trial = client.post("/api/sample?with_workbook=true").raise_for_status().json()
            base = f"/api/tasks/{trial['id']}"
            workbook = next(doc for doc in trial["documents"] if doc["role"] == "workbook")
            self.assertTrue(workbook["is_sample"])
            self.assertEqual(client.get(f"{base}/documents/{workbook['id']}").raise_for_status().content, fixture)
            self.assertEqual(client.post(base + "/exports/conditions").status_code, 422)

            items = client.get(base + "/changes").raise_for_status().json()
            mass = next(item for item in items if item["topic"] == "壁障总质量")
            update = {key: mass[key] for key in ("topic", "kind", "fields", "revision")}
            update.update(status="approved", review_note="联调确认")
            client.patch(f"{base}/changes/{mass['id']}", json=update).raise_for_status()
            output = client.post(base + "/exports/conditions").raise_for_status().content
            book = load_workbook(io.BytesIO(output), read_only=True)
            try:
                suggestion, = list(book.active.values)[1:]
                self.assertEqual(suggestion[14], "CIASI!F9")
                self.assertIn("照片联调样例", suggestion[15])
                meta = dict(book["导出说明"].values)
                self.assertIn("照片联调样例", meta["工况表用途"])
                self.assertEqual(meta["工况表 SHA-256"], hashlib.sha256(fixture).hexdigest())
            finally:
                book.close()
            self.assertEqual(PHOTO_FIXTURE.read_bytes(), fixture)

    def test_replace_workbook_after_review_preserves_records_and_originals(self):
        original = PHOTO_FIXTURE.read_bytes()
        fixture = load_workbook(PHOTO_FIXTURE)
        fixture["CIASI"]["O3"] = "壁障总质量"
        modified = io.BytesIO()
        fixture.save(modified)
        fixture.close()
        replacement = modified.getvalue()
        with TestClient(app) as client:
            task = client.post("/api/sample").json()
            base = "/api/tasks/" + task["id"]
            items = client.get(base + "/changes").json()
            mass = next(item for item in items if item["topic"] == "壁障总质量")
            update = {key: mass[key] for key in ("topic", "kind", "fields", "revision")}
            update.update(status="approved", review_note="已核对质量")
            self.assertEqual(client.patch(f"{base}/changes/{mass['id']}", json=update).status_code, 200)
            reviewed = client.get(base + "/changes").json()

            def attach(data, previous_id=""):
                return client.put(base + "/workbook", data={"previous_id": previous_id},
                                  files={"workbook": ("工况联调.xlsx", data)})

            def active_workbook(result):
                return next(document for document in result["documents"] if document["role"] == "workbook")

            def location(expected, data):
                export = client.post(base + "/exports/conditions")
                self.assertEqual(export.status_code, 200, export.text[:200])
                book = load_workbook(io.BytesIO(export.content), read_only=True)
                try:
                    self.assertEqual(list(book.active.values)[1][14], expected)
                    meta = dict(book["导出说明"].values)
                    self.assertEqual(meta["工况表 SHA-256"], hashlib.sha256(data).hexdigest())
                finally:
                    book.close()

            first = attach(original)
            self.assertEqual(first.status_code, 200, first.text)
            first_id = active_workbook(first.json())["id"]
            location("CIASI!F9", original)
            self.assertEqual(attach(b"invalid", first_id).status_code, 422)
            second = attach(replacement, first_id)
            self.assertEqual(second.status_code, 200, second.text)
            second_id = active_workbook(second.json())["id"]
            self.assertNotEqual(first_id, second_id)
            self.assertEqual([document["id"] for document in second.json()["workbook_history"]], [first_id])
            self.assertEqual(attach(original, first_id).status_code, 409)
            retry = attach(replacement, first_id)
            self.assertEqual(active_workbook(retry.json())["id"], second_id)
            location("CIASI!O9", replacement)
            self.assertEqual(client.get(base + "/changes").json(), reviewed)
            self.assertEqual(client.get(f"{base}/documents/{first_id}").content, original)
            self.assertEqual(client.get(f"{base}/documents/{second_id}").content, replacement)

    def test_attach_template_after_review_keeps_source_slides_editable(self):
        def template_bytes(title, width):
            presentation = Presentation()
            presentation.slide_width = Inches(width)
            slide = presentation.slides.add_slide(presentation.slide_layouts[0])
            slide.shapes.title.text = title
            buffer = io.BytesIO()
            presentation.save(buffer)
            return buffer.getvalue()

        original = template_bytes("测试模板原页 A", 10)
        replacement = template_bytes("测试模板原页 B", 13.333)
        with TestClient(app) as client:
            task = client.post("/api/sample").json()
            base = "/api/tasks/" + task["id"]
            items = client.get(base + "/changes").json()
            mass = next(item for item in items if item["topic"] == "壁障总质量")
            review = {key: mass[key] for key in ("topic", "kind", "fields", "revision")}
            review.update(status="approved", review_note="质量送审联调")
            self.assertEqual(client.patch(f"{base}/changes/{mass['id']}", json=review).status_code, 200)
            reviewed = client.get(base + "/changes").json()

            def attach(data, previous_id=""):
                return client.put(base + "/template", data={"previous_id": previous_id},
                                  files={"template": ("部门联调模板.pptx", data)})

            def check_deck(title, width):
                exported = client.post(base + "/exports/brief")
                self.assertEqual(exported.status_code, 200, exported.text[:160])
                deck = Presentation(io.BytesIO(exported.content))
                self.assertEqual(deck.slides[0].shapes.title.text, title)
                self.assertEqual(deck.slide_width, Inches(width))
                cover = "\n".join(shape.text for shape in deck.slides[1].shapes if shape.has_text_frame)
                self.assertIn("部门联调模板.pptx", cover)
                self.assertIn("工作台已确认 1 项", cover)
                self.assertTrue(any(shape.has_table for slide in deck.slides for shape in slide.shapes))

            first = attach(original)
            self.assertEqual(first.status_code, 200, first.text)
            first_id = next(doc["id"] for doc in first.json()["documents"] if doc["role"] == "template")
            check_deck("测试模板原页 A", 10)
            self.assertEqual(attach(b"invalid", first_id).status_code, 422)
            second = attach(replacement, first_id)
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual([doc["id"] for doc in second.json()["template_history"]], [first_id])
            self.assertEqual(attach(original, first_id).status_code, 409)
            check_deck("测试模板原页 B", 13.333)
            self.assertEqual(client.get(f"{base}/documents/{first_id}").content, original)
            self.assertEqual(client.get(base + "/changes").json(), reviewed)

    def test_corrupted_olc_formula_requires_pdf_review(self):
        with TestClient(app) as client:
            task = client.post("/api/sample").json()
            base = "/api/tasks/" + task["id"]
            items = client.get(base + "/changes").json()
            item = next(c for c in items if c["new"] and c["new"]["number"] == "4.2.4.2.2.2")
            self.assertEqual(item["source_checks"], ["old", "new"])
            self.assertEqual((item["kind"], item["status"], item["fields"]), ("uncertain", "pending", []))
            self.assertEqual((item["old"]["page"], item["new"]["page"]), (21, 61))
            change_path = f"{base}/changes/{item['id']}"
            preview = client.get(change_path + "/text-diff", params={"revision": item["revision"]})
            self.assertEqual(preview.json(), {"status": "source_check"})
            source = item["new"]
            self.assertTrue(client.get(f"{base}/documents/{source['document']}/pages/61").content.startswith(b"\x89PNG"))
            update = {key: item[key] for key in ("topic", "kind", "fields", "revision")}
            update.update(status="needs_edit", review_note="回查积分符号和积分区间")
            self.assertEqual(client.patch(change_path, json=update).status_code, 200)
            draft = client.post(base + "/exports/brief")
            slide = Presentation(io.BytesIO(draft.content)).slides[1]
            text = "\n".join(s.text for s in slide.shapes if s.has_text_frame)
            self.assertIn("请核对 PDF 原页", text)
            self.assertIn("PDF 第 61 页", text)
            self.assertNotIn("\ufffd", text)
            diff = client.post(base + "/exports/diff")
            workbook = load_workbook(io.BytesIO(diff.content), read_only=True)
            try:
                headers, *rows = list(workbook.active.values)
                row = next(row for row in rows if row[0] == item["id"])
                self.assertEqual(row[headers.index("摘录需核对")], "旧版、新版")
            finally:
                workbook.close()

    def test_mpdb_intrusion_keeps_thresholds_separate_from_olc_formula(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback), ExitStack() as stack:
                if fallback:
                    stack.enter_context(patch("backend.analysis.subprocess.run", side_effect=FileNotFoundError))
                client = stack.enter_context(TestClient(app))
                sample = client.post("/api/sample")
                self.assertEqual(sample.status_code, 201, sample.text[:240])
                base = f"/api/tasks/{sample.json()['id']}"
                items = client.get(base + "/changes").json()
                intrusion = next(c for c in items if (c["new"] or {}).get("number") == "4.2.4.2.2.3")
                olc = next(c for c in items if (c["new"] or {}).get("number") == "4.2.4.2.2.2")
                self.assertEqual((intrusion["old"]["number"], intrusion["old"]["page"], intrusion["new"]["page"]),
                                 ("4.2.3", 21, 61))
                self.assertEqual((intrusion["kind"], intrusion["status"], intrusion["source_checks"]),
                                 ("modified", "pending", []))
                self.assertIn("630 mm 调整为 675 mm", intrusion["note"])
                self.assertIn("大于 4 个调整为大于 16 个", intrusion["note"])
                self.assertEqual(intrusion["fields"], [])
                self.assertEqual(olc["source_checks"], ["old", "new"])
                self.assertNotIn("壁障侵入深度", olc["new"]["text"])
                update = {key: intrusion[key] for key in ("topic", "kind", "fields", "revision")}
                update.update(status="approved", review_note="已回查侵入深度和连续单元数")
                self.assertEqual(client.patch(f"{base}/changes/{intrusion['id']}", json=update).status_code, 200)
                draft = client.post(base + "/exports/brief")
                slide = Presentation(io.BytesIO(draft.content)).slides[1]
                text = "\n".join(shape.text for shape in slide.shapes if shape.has_text_frame)
                self.assertIn(intrusion["note"], text)
                self.assertIn("工程师记录　已回查侵入深度和连续单元数", text)
                self.assertIn("PDF 第 61 页", text)
                self.assertEqual(client.post(base + "/exports/conditions").status_code, 422)

    def test_mpdb_compatibility_ratings_have_grade_order_and_source_pages(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback), ExitStack() as stack:
                if fallback:
                    stack.enter_context(patch("backend.analysis.subprocess.run", side_effect=FileNotFoundError))
                client = stack.enter_context(TestClient(app))
                sample = client.post("/api/sample")
                self.assertEqual(sample.status_code, 201, sample.text[:240])
                base = f"/api/tasks/{sample.json()['id']}"
                rows = client.get(base + "/changes").json()
                item = next(row for row in rows if row["topic"] == "车辆兼容性评定")
                self.assertEqual((item["kind"], item["status"], item["fields"]), ("modified", "pending", []))
                self.assertEqual((item["old"]["page"], item["new"]["page"]), (19, 59))
                self.assertIn("优秀/良好/一般/较差", item["note"])
                self.assertIn("SD(mm) ≤80/≤115/≤150/>150 → ≤90/≤120/≤150/>150", item["note"])
                self.assertIn("OLC(g) ≤34/≤38/≤42/>42 → ≤32/≤36/≤40/>40", item["note"])
                self.assertIn("20×20 → 10×10 mm", item["note"])

                incomplete = Clause(**item["new"])
                incomplete.text = incomplete.text.replace("≤120", "", 1)
                review_only = candidate(Clause(**item["old"]), incomplete, "条款号与主题")
                self.assertEqual(review_only["kind"], "uncertain")
                self.assertIn("未能完整读取", review_only["note"])

                update = {key: item[key] for key in ("topic", "kind", "fields", "revision")}
                update.update(status="approved", review_note="")
                self.assertEqual(client.patch(f"{base}/changes/{item['id']}", json=update).status_code, 200)
                draft = client.post(base + "/exports/brief")
                slide = Presentation(io.BytesIO(draft.content)).slides[1]
                text = "\n".join(shape.text for shape in slide.shapes if shape.has_text_frame)
                self.assertIn(item["note"], text)
                self.assertIn("PDF 第 19 页", text)
                self.assertIn("PDF 第 59 页", text)
                self.assertEqual(client.post(base + "/exports/conditions").status_code, 422)

    def test_ppt_appendix_retains_confirmed_explanations_and_review_notes(self):
        with TestClient(app) as client:
            task = client.post("/api/sample").raise_for_status().json()
            base = f"/api/tasks/{task['id']}"
            items = client.get(base + "/changes").raise_for_status().json()
            trial = [row for row in items if row["group"] == "test" and row["kind"] == "modified"][:8]
            targets = [row for row in items if row["topic"] in {"车辆兼容性评定", "壁障侵入深度"}]
            pending = next(row for row in items if row["kind"] == "uncertain" and row["group"] == "rating")
            for row in trial + targets + [pending]:
                update = {key: row[key] for key in ("topic", "kind", "fields", "revision")}
                update.update(status="needs_edit" if row is pending else "approved",
                              reviewed_explanation=f"联调送审说明 {row['id']}", review_note=f"联调工程师记录 {row['id']}")
                client.patch(f"{base}/changes/{row['id']}", json=update).raise_for_status()

            payload = client.post(base + "/exports/brief").raise_for_status().content
            slides = Presentation(io.BytesIO(payload)).slides
            contents = ["\n".join(shape.text for shape in slide.shapes if shape.has_text_frame) for slide in slides]
            supplement = [content for content in contents if "补充审核条款" in content]
            self.assertEqual(len(supplement), 2)
            for row in targets + [pending]:
                content, = (part for part in supplement if f"#{row['id']}  " in part)
                self.assertIn(f"变化说明　联调送审说明 {row['id']}", content)
                self.assertIn(f"工程师记录　联调工程师记录 {row['id']}", content)
                self.assertIn("需核验 /" if row is pending else "工作台已确认 /", content)
                for source in (row["old"], row["new"]):
                    if source:
                        self.assertIn(f"{source['number']} · PDF 第 {source['page']} 页", content)
                self.assertEqual(sum(f"#{row['id']}  " in part for part in contents), 1)
            self.assertTrue(any("候选条款索引" in content for content in contents))

    def test_text_diff_preserves_evidence_and_ignores_layout_whitespace(self):
        self.assertEqual(text_diff("速度 ５０ km/h\n公差 ±1 km/h", "速度 50 km/h 公差 ±1 km/h"), {"status": "same"})
        self.assertEqual(text_diff(None, "新版条文"), {"status": "unavailable"})
        self.assertEqual(text_diff("旧" * 4001, "新版条文"), {"status": "too_long"})
        preview = text_diff("位置 100 mm。", "位置 100 mm，向后调整。")
        for side, original in (("old", "位置 100 mm。"), ("new", "位置 100 mm，向后调整。")):
            self.assertEqual("".join(part["text"] for part in preview[side]), original)
            self.assertFalse(any("100" in part["text"] for part in preview[side] if part["changed"]))

    def test_photo_layout_distinguishes_version_scheme_and_target_type(self):
        fields = {"壁障总质量", "车辆与壁障碰撞速度", "壁障下表面距地高度", "台车轴距"}
        targets = versioned_workbook_targets(PHOTO_FIXTURE, "MPDB", fields, "2023", "2026")
        self.assertEqual(targets["壁障总质量"][0], "CIASI!F9")
        self.assertIn("示意图", targets["壁障总质量"][1])
        self.assertEqual(targets["车辆与壁障碰撞速度"][0], "CIASI!L9")
        self.assertEqual(targets["壁障下表面距地高度"][0], "CIASI!G9")
        self.assertIn("人工核对", targets["壁障下表面距地高度"][1])
        self.assertEqual(targets["台车轴距"][0], "待映射")
        old_reference = versioned_workbook_targets(PHOTO_FIXTURE, "MPDB", fields, "2023", "2027")
        self.assertEqual(old_reference["壁障总质量"][0], "CIASI!F5")
        revision = versioned_workbook_targets(PHOTO_FIXTURE, "MPDB", fields, "2023 版（2024 年修订）", "2027")
        self.assertEqual(revision["壁障总质量"][0], "待映射")
        book = load_workbook(PHOTO_FIXTURE)
        revised_fixture = Path(test_directory.name) / "revised_conditions.xlsx"
        book["CIASI"]["B5"] = "C-IASI（2023 版 2024 年修订）"
        book.save(revised_fixture)
        book.close()
        revised_reference = versioned_workbook_targets(revised_fixture, "MPDB", fields, "2023 版（2024 年修订）", "2027")
        self.assertEqual(revised_reference["壁障总质量"][0], "CIASI!F5")
        self.assertIn("旧版参照", old_reference["壁障总质量"][1])

    def test_model_batches_resume_without_mutating_local_candidates(self):
        requests = []
        real_client = httpx.Client
        env = {"REGULATION_LLM_ENDPOINT": "http://127.0.0.1:9999/chat/completions",
               "REGULATION_LLM_MODEL": "fixture", "REGULATION_LLM_API_KEY": "test-only"}

        def gateway(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer test-only")
            payload = json.loads(request.content)
            clauses = json.loads(payload["messages"][1]["content"])
            self.assertGreater(len(clauses), 0)
            self.assertLessEqual(len(clauses), 6)
            for clause in clauses:
                for side in ("old", "new"):
                    self.assertTrue(clause[side]["clause"])
                    self.assertGreaterEqual(clause[side]["page"], 1)
                    self.assertLessEqual(len(clause[side]["text"]), 1600)
            ids = [clause["id"] for clause in clauses]
            requests.append(ids)
            if len(requests) == 3:
                raise RuntimeError("simulated interruption after a saved batch")
            if len(requests) == 5:
                return httpx.Response(401, json={"error": "fixture authorization failure"})
            explanations = [{"id": item_id, "explanation": "联调说明，需人工核对"} for item_id in ids]
            if len(requests) == 2:
                explanations.append(explanations[0])
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(explanations)}}]})

        def mock_client(**options):
            self.assertFalse(options["follow_redirects"])
            self.assertFalse(options["trust_env"])
            return real_client(transport=httpx.MockTransport(gateway), **options)

        with TestClient(app) as client, patch.dict(os.environ, env), patch("backend.model.httpx.Client", side_effect=mock_client):
            created = client.post("/api/sample")
            self.assertEqual(created.status_code, 201, created.text)
            task_id = created.json()["id"]
            base = "/api/tasks/" + task_id
            self.assertEqual(client.get(base).json()["status"], "failed")
            self.assertEqual(client.get(base + "/changes").json(), [])
            with connection() as db:
                saved = read(db, task_id)
            self.assertEqual(saved["model_checkpoint"]["processed"], sorted(requests[0]) + sorted(requests[1]))
            self.assertEqual({c["id"] for c in saved["changes"] if c.get("model_note")}, set(requests[0]))
            self.assertEqual(client.post(base + "/analyze").status_code, 202)
            task = client.get(base).json()
            self.assertEqual(task["status"], "ready", task["progress"])
            self.assertEqual(requests[2], requests[3])
            self.assertFalse(set(requests[3]) & (set(requests[0]) | set(requests[1])))
            self.assertEqual(len(requests), 5)
            self.assertIn("部分公司模型说明未生成，已保留本地候选和原文。", task["warnings"])
            results = client.get(base + "/changes").json()
            self.assertEqual({c["id"] for c in results if c.get("model_note")}, set(requests[0]) | set(requests[3]))
            with connection() as db:
                stored = read(db, task_id)
            self.assertEqual(
                [{key: val for key, val in row.items() if key != "model_note"} for row in stored["changes"]],
                [{key: val for key, val in row.items() if key != "model_note"} for row in saved["changes"]],
            )

    def test_workbook_location_requires_unique_condition_and_field(self):
        from pathlib import Path

        book = Workbook()
        sheet = book.active
        sheet.title = "碰撞工况"
        sheet.append(["工况", "壁障总质量", "台车轮距"])
        sheet.append(["MPDB", 1400, 1500])
        sheet.append(["侧面碰撞", 1500, 1600])
        ambiguous = book.create_sheet("历史记录")
        ambiguous.append(["试验工况", "台车轮距"])
        ambiguous.append(["MPDB", 1500])
        path = Path(test_directory.name) / "sample-workbook.xlsx"
        book.save(path)
        before = path.read_bytes()
        self.assertEqual(workbook_locations(path, "MPDB", {"壁障总质量", "台车轮距"}), {"壁障总质量": "碰撞工况!B2"})
        self.assertEqual(path.read_bytes(), before)

    def test_review_and_export_real_pilot(self):
        hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for _, path in sample_files()}
        fixture_bytes = PHOTO_FIXTURE.read_bytes()
        with TestClient(app) as client, ExitStack() as inputs:
            files = [(side + "_pdf", (path.name, inputs.enter_context(path.open("rb")), "application/pdf"))
                     for side, path in sample_files()]
            files.append(("workbook", (PHOTO_FIXTURE.name, fixture_bytes)))
            initial = client.post("/api/tasks", data={"metadata": '{"title":"MPDB 送审试点"}'}, files=files)
            self.assertEqual(initial.status_code, 201, initial.text)
            task_path = "/api/tasks/" + initial.json()["id"]
            task = client.get(task_path).json()
            self.assertEqual(task["status"], "ready", task["progress"])
            items = client.get(task_path + "/changes").json()
            self.assertGreaterEqual(task["counts"]["modified"], 10)
            self.assertEqual({c["group"] for c in items}, {"test", "rating", "knee"})
            expected_references = {
                "D.3.7.2": (136, {"TD 003": "儿童约束系统推荐清单"}),
                "D.3.7.3": (137, {"TD 003": "儿童约束系统推荐清单"}),
                "D.6.1": (138, {"TD 012": "AC-MPDB标定技术要求"}),
                "D.7.4": (147, {"TD 002": "假人空间位置测量要求"}),
            }
            references = {c["new"]["number"]: (c["new"]["page"], c["technical_files"]) for c in items if c["technical_files"]}
            self.assertEqual(references, expected_references)
            for new_number, old_number, old_page, new_page in (
                ("D.3.7.3", "3.7.3", 7, 137),
                ("D.7.9.1", "7.9.1", 22, 148),
                ("E.4.4.1", "4.4.1", 6, 150),
            ):
                with self.subTest(new_number=new_number):
                    item = next(c for c in items if c["new"] and c["new"]["number"] == new_number)
                    self.assertIsNotNone(item["old"])
                    self.assertEqual((item["old"]["number"], item["old"]["page"], item["new"]["page"]),
                                     (old_number, old_page, new_page))
                    self.assertEqual((item["kind"], item["method"], item["status"]), ("modified", "条款号与句首", "pending"))
            seatbelt = next(c for c in items if c["new"] and c["new"]["number"] == "4.2.2.1.5.6")
            self.assertIsNone(seatbelt["old"])
            self.assertFalse(any(c["topic"] in {"所示", "节中描述的程序", "节调整座椅及确定座椅 H 点"} for c in items))
            for item in items:
                if item["new"]:
                    expected = {"test": "D.", "rating": "4.2", "knee": "E."}[item["group"]]
                    self.assertTrue(item["new"]["number"].startswith(expected), item["new"])
            mass = next(c for c in items if c["topic"] == "壁障总质量")
            self.assertEqual((mass["old"]["number"], mass["old"]["page"]), ("6.1.1", 9))
            self.assertEqual((mass["new"]["number"], mass["new"]["page"]), ("D.6.1.1", 138))
            field = mass["fields"][0]
            self.assertEqual((field["old"], field["new"], field["unit"]), ("1400", "1650", "kg"))
            self.assertEqual((field["old_tolerance"], field["new_tolerance"]), ("±20 kg", "±20 kg"))
            preview_path = f"{task_path}/changes/{mass['id']}/text-diff"
            response = client.get(preview_path, params={"revision": mass["revision"]})
            self.assertEqual(response.status_code, 200, response.text)
            preview = response.json()
            self.assertEqual(preview["status"], "changed")
            for side, value in (("old", "1400"), ("new", "1650")):
                parts = preview[side]
                self.assertEqual("".join(part["text"] for part in parts), mass[side]["text"])
                self.assertIn(value, [part["text"].strip() for part in parts if part["changed"]])
            self.assertEqual(client.get(preview_path, params={"revision": mass["revision"] + 1}).status_code, 409)
            expected = {
                "壁障总质量": ("1400", "1650", "kg"),
                "重心距前轴向后": ("1000", "1300", "mm"),
                "重心距地面": ("500", "520", "mm"),
                "壁障前表面至台车重心": ("2290", "2615", "mm"),
                "壁障下表面距地高度": ("150", "120", "mm"),
                "壁障外侧边缘至纵向中心线": ("850", "900", "mm"),
                "台车轮距": ("1500", "1570", "mm"),
                "台车轴距": ("3000", "2720", "mm"),
                "接口平板宽度": ("1700", "1800", "mm"),
                "接口平板高度": ("650", "825", "mm"),
            }
            actual = {f["name"]: (f["old"], f["new"], f["unit"]) for c in items for f in c["fields"]}
            self.assertEqual(actual, expected)
            for topic in ("车辆与壁障碰撞速度", "驾驶员侧重叠率"):
                self.assertEqual(next(c for c in items if c["topic"] == topic)["fields"], [])
            evidence = mass["new"]
            rendered = client.get(f"{task_path}/documents/{evidence['document']}/pages/{evidence['page']}")
            self.assertEqual(rendered.status_code, 200)
            self.assertTrue(rendered.content.startswith(b"\x89PNG"))
            self.assertEqual(client.post(task_path + "/exports/conditions").status_code, 422)
            update = {key: mass[key] for key in ("kind", "topic", "fields", "revision")}
            condition = field["condition"] + "（联调核对）"
            update["fields"] = [{**field, "new_tolerance": "±20 kg（按原文）", "condition": condition}]
            explanation = "壁障总质量由 1400 kg 调整为 1650 kg，两版公差均为 ±20 kg。"
            update.update(status="approved", review_note="集成测试确认记录", reviewed_explanation=explanation)
            patch_path = f"{task_path}/changes/{mass['id']}"
            self.assertEqual(client.patch(patch_path, json=update).status_code, 200)
            self.assertEqual(client.patch(patch_path, json=update).status_code, 409)
            saved = next(c for c in client.get(task_path + "/changes").json() if c["id"] == mass["id"])
            self.assertEqual(saved["review_note"], "集成测试确认记录")
            self.assertEqual(saved["status"], "approved")
            self.assertEqual(saved["reviewed_explanation"], explanation)
            self.assertEqual(saved["note"], mass["note"])
            for kind in ("diff", "conditions", "brief"):
                download = client.post(task_path + "/exports/" + kind)
                self.assertEqual(download.status_code, 200, download.text[:300])
                stream = io.BytesIO(download.content)
                if kind == "brief":
                    slides = Presentation(stream).slides
                    self.assertGreater(len(slides), 9)
                    self.assertTrue(any("送审草稿" in s.text for s in slides[0].shapes if s.has_text_frame))
                    self.assertTrue(any("1650" in s.text for s in slides[1].shapes if s.has_text_frame))
                    detail_text = "\n".join(s.text for s in slides[1].shapes if s.has_text_frame)
                    self.assertIn(f"变化说明　{explanation}", detail_text)
                    self.assertIn("工程师记录　集成测试确认记录", detail_text)
                    parameter_rows = [tuple(cell.text for cell in row.cells)
                                      for slide in slides for shape in slide.shapes if shape.has_table
                                      for row in list(shape.table.rows)[1:]]
                    self.assertEqual(len(parameter_rows), len(expected))
                    mass_row = next(row for row in parameter_rows if "壁障总质量" in row[0])
                    self.assertIn("工作台已确认", mass_row[0])
                    self.assertIn("1400 kg", mass_row[1])
                    self.assertIn("6.1.1 · PDF 第 9 页", mass_row[1])
                    self.assertIn("公差 ±20 kg（按原文）", mass_row[2])
                    self.assertIn("D.6.1.1 · PDF 第 138 页", mass_row[2])
                    self.assertEqual(mass_row[3], condition)
                    self.assertTrue(any("待审核" in row[0] for row in parameter_rows))
                    expected_ids = {c["id"] for c in items if c["kind"] not in {"unchanged", "renumbered"}}
                    import re

                    slide_text = "\n".join(s.text for slide in slides for s in slide.shapes if s.has_text_frame)
                    self.assertEqual({int(n) for n in re.findall(r"#(\d+)", slide_text)}, expected_ids)
                    for code in ("TD 002", "TD 003", "TD 012"):
                        self.assertIn(f"核对 {code}", slide_text)
                else:
                    workbook = load_workbook(stream, read_only=True)
                    self.assertEqual(workbook.active.max_row, 2 if kind == "conditions" else len(items) + 1)
                    if kind == "conditions":
                        row = list(workbook.active.values)[1]
                        self.assertEqual(row[14], "CIASI!F9")
                        self.assertIn("示意图", row[15])
                    else:
                        diff_headers, *diff_rows = list(workbook.active.values)
                        reference_col = diff_headers.index("新版技术文件")
                        self.assertIn("TD 002《假人空间位置测量要求》", {row[reference_col] for row in diff_rows})
                        detail = next(row for row in diff_rows if row[0] == mass["id"])
                        self.assertEqual(detail[diff_headers.index("送审说明")], explanation)
                        self.assertEqual(detail[diff_headers.index("人工记录")], "集成测试确认记录")
                        rows = list(workbook["结构化参数"].values)
                        mass_row = next(row for row in rows[1:] if row[0] == mass["id"])
                        self.assertEqual(len(rows), len(expected) + 1)
                        self.assertIn("±20 kg（按原文）", mass_row)
                        self.assertIn(condition, mass_row)
                    workbook.close()

            # Correcting a correspondence must withdraw its approved parameter
            # without discarding either source or the previous review.
            self.assertEqual(client.post(patch_path + "/unpair", json={"revision": mass["revision"]}).status_code, 409)
            response = client.post(patch_path + "/unpair", json={"revision": saved["revision"]})
            self.assertEqual(response.status_code, 200, response.text)
            split = response.json()
            self.assertEqual(split["new"]["id"], mass["id"])
            self.assertGreater(split["old"]["id"], max(c["id"] for c in items))
            for side in ("old", "new"):
                self.assertEqual(split[side][side], mass[side])
                self.assertEqual(split[side]["kind"], "uncertain")
                self.assertEqual(split[side]["status"], "pending")
                self.assertEqual(split[side]["fields"], [])
            self.assertEqual(client.get(task_path).json()["approved"], 0)
            self.assertEqual(client.post(task_path + "/exports/conditions").status_code, 422)
            self.assertEqual(client.post(patch_path + "/unpair", json={"revision": saved["revision"]}).status_code, 409)
            diff = client.post(task_path + "/exports/diff")
            self.assertEqual(diff.status_code, 200)
            workbook = load_workbook(io.BytesIO(diff.content), read_only=True)
            history = list(workbook["解除配对记录"].values)[1]
            self.assertEqual(history[7:9], ("人工确认", "集成测试确认记录"))
            self.assertIn("1650", history[9])
            self.assertEqual(history[10], explanation)
            workbook.close()
            repaired = client.post(patch_path + "/pair", json={
                "counterpart_id": split["old"]["id"], "revision": split["new"]["revision"],
                "counterpart_revision": split["old"]["revision"],
            })
            self.assertEqual(repaired.status_code, 200, repaired.text)
            self.assertEqual(repaired.json()["status"], "pending")
            self.assertEqual(repaired.json()["fields"], mass["fields"])
            split_again = client.post(patch_path + "/unpair", json={"revision": repaired.json()["revision"]})
            self.assertEqual(split_again.status_code, 200, split_again.text)
            self.assertGreater(split_again.json()["old"]["id"], split["old"]["id"])
        self.assertEqual(hashes, {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in hashes})
        self.assertEqual(PHOTO_FIXTURE.read_bytes(), fixture_bytes)

    def test_revised_rating_requires_matching_version_declaration(self):
        sources = sample_files()
        revised = sources[1][1].with_name("车内乘员安全指数-正面50%偏置碰撞评价规程（2023版2024年修订）.pdf")
        with TestClient(app) as client:
            for label, rating, expected in (
                ("2023 原版", revised, "failed"),
                ("2023 版（2024 年修订）", revised, "ready"),
                ("2023 版（2024 年修订）", sources[1][1], "failed"),
            ):
                with self.subTest(label=label, rating=rating.name), ExitStack() as inputs:
                    selected = [sources[0], ("old", rating), *sources[2:]]
                    files = [(side + "_pdf", (path.name, inputs.enter_context(path.open("rb")))) for side, path in selected]
                    response = client.post("/api/tasks", data={"metadata": json.dumps({"title": "版本回归", "old_version": label})}, files=files)
                    self.assertEqual(response.status_code, 201, response.text)
                    task_path = "/api/tasks/" + response.json()["id"]
                    task = client.get(task_path).json()
                    self.assertEqual(task["status"], expected, task["progress"])
                    if expected == "failed":
                        self.assertIn("2024 年修订", task["progress"])
                        self.assertEqual(client.get(task_path + "/changes").json(), [])
                        self.assertEqual(client.post(task_path + "/exports/diff").status_code, 409)
                    else:
                        rating_doc = next(doc for doc in task["documents"] if doc["name"] == rating.name)
                        self.assertEqual(rating_doc["detected_version"], "2023")
                        self.assertEqual(rating_doc["detected_revision"], "2024")
                        response = client.post(task_path + "/exports/diff")
                        workbook = load_workbook(io.BytesIO(response.content), read_only=True)
                        try:
                            sources_text = "\n".join(str(value) for row in workbook["导出说明"].values for value in row)
                            self.assertIn("2023 版 · 2024 年修订", sources_text)
                        finally:
                            workbook.close()

    def test_partial_baseline_keeps_uncovered_groups_as_extracts(self):
        paths = [sample_files()[0], sample_files()[-1]]
        with TestClient(app) as client, ExitStack() as inputs:
            files = [(side + "_pdf", (path.name, inputs.enter_context(path.open("rb")))) for side, path in paths]
            created = client.post("/api/tasks", data={"metadata": '{"title":"仅旧版试验规程"}'}, files=files)
            self.assertEqual(created.status_code, 201, created.text)
            base = "/api/tasks/" + created.json()["id"]
            task = client.get(base).json()
            self.assertEqual(task["status"], "ready", task["progress"])
            changes = client.get(base + "/changes").json()
            extracts = [item for item in changes if item["group"] in {"rating", "knee"}]
            self.assertEqual({item["group"] for item in extracts}, {"rating", "knee"})
            self.assertTrue(all(item["kind"] == "extracted" and not item["old"] for item in extracts))
            self.assertEqual(task["coverage"], {"old": ["test"], "new": ["knee", "rating", "test"]})
            mass = next(item for item in changes if item["topic"] == "壁障总质量")
            self.assertEqual(mass["kind"], "modified")
            self.assertTrue(mass["fields"])
            item = extracts[0]
            path = f"{base}/changes/{item['id']}"
            update = {key: item[key] for key in ("topic", "fields", "revision")}
            update.update(kind="added", status="approved", review_note="缺件联调")
            rejected = client.patch(path, json=update)
            self.assertEqual(rejected.status_code, 422, rejected.text)
            self.assertIn("缺少旧版", rejected.json()["detail"])
            update["kind"] = "extracted"
            self.assertEqual(client.patch(path, json=update).status_code, 200)
            self.assertEqual(client.post(base + "/exports/conditions").status_code, 422)
            draft = client.post(base + "/exports/brief")
            slides = Presentation(io.BytesIO(draft.content)).slides
            detail = "\n".join(shape.text for shape in slides[1].shapes if shape.has_text_frame)
            self.assertIn("新版摘录", detail)

    def test_new_version_only_with_attachments(self):
        _, new = sample_files()[-1]
        workbook = io.BytesIO()
        Workbook().save(workbook)
        template = io.BytesIO()
        Presentation().save(template)
        metadata = {"title": "新版摘录", "new_version": "2026"}
        with TestClient(app) as client, new.open("rb") as pdf:
            response = client.post("/api/tasks", data={"metadata": json.dumps(metadata)}, files=[
                ("new_pdf", (new.name, pdf, "application/pdf")),
                ("workbook", ("工况.xlsx", workbook.getvalue())),
                ("template", ("部门模板.pptx", template.getvalue())),
            ])
            self.assertEqual(response.status_code, 201, response.text)
            task_path = "/api/tasks/" + response.json()["id"]
            task = client.get(task_path).json()
            self.assertEqual(task["status"], "ready", task["progress"])
            self.assertEqual({d["role"] for d in task["documents"]}, {"new", "template", "workbook"})
            self.assertEqual({c["kind"] for c in client.get(task_path + "/changes").json()}, {"extracted"})
            deck = client.post(task_path + "/exports/brief")
            self.assertEqual(deck.status_code, 200)
            self.assertGreaterEqual(len(Presentation(io.BytesIO(deck.content)).slides), 1)

    def test_pair_unmatched_mpdb_clauses_with_audit_trail(self):
        with TestClient(app) as client:
            response = client.post("/api/sample")
            self.assertEqual(response.status_code, 201, response.text)
            base = "/api/tasks/" + response.json()["id"]
            items = client.get(base + "/changes").json()
            old = next(c for c in items if c["old"] and c["old"]["number"] == "2.2.6" and c["group"] == "test")
            new = next(c for c in items if c["new"] and c["new"]["number"] == "D.2.2.7")
            self.assertIsNone(old["new"])
            self.assertIsNone(new["old"])
            change_url = f"{base}/changes/{old['id']}"
            update = {key: old[key] for key in ("kind", "topic", "fields", "revision")}
            update.update(status="needs_edit", review_note="核对支架固定范围")
            saved = client.patch(change_url, json=update)
            self.assertEqual(saved.status_code, 200, saved.text)
            pairing = {"counterpart_id": new["id"], "revision": old["revision"], "counterpart_revision": new["revision"]}
            self.assertEqual(client.post(change_url + "/pair", json=pairing).status_code, 409)
            pairing["revision"] = saved.json()["revision"]
            result = client.post(change_url + "/pair", json=pairing)
            self.assertEqual(result.status_code, 200, result.text)
            paired = result.json()
            expected_kind = "uncertain" if old["source_checks"] or new["source_checks"] else "modified"
            self.assertEqual((paired["status"], paired["kind"], paired["method"]), ("pending", expected_kind, "人工配对"))
            self.assertEqual((paired["old"], paired["new"]), (old["old"], new["new"]))
            self.assertEqual(paired["review_note"], "核对支架固定范围")
            self.assertEqual(client.post(change_url + "/pair", json=pairing).status_code, 409)
            after = client.get(base + "/changes").json()
            self.assertEqual(len(after), len(items) - 1)
            self.assertEqual(next(c for c in after if c["id"] == old["id"]), paired)
            self.assertFalse(any(c["id"] == new["id"] for c in after))
            download = client.post(base + "/exports/diff")
            self.assertEqual(download.status_code, 200)
            book = load_workbook(io.BytesIO(download.content), read_only=True)
            rows = list(book["人工配对记录"].values)
            self.assertEqual(len(rows), 2)
            self.assertIn("2.2.6", rows[1][4])
            self.assertIn("D.2.2.7", rows[1][5])
            self.assertEqual(rows[1][6], "核对支架固定范围")
            book.close()

    def test_excluded_documents_stop_analysis(self):
        files = [
            next((SAMPLES / "2023").glob("车外行人安全指数-行人保护*.pdf")),
            next((SAMPLES / "2023").glob("车辆辅助安全指数-车道辅助*评价*.pdf")),
        ]
        with TestClient(app) as client:
            for path in files:
                with self.subTest(document=path.name), path.open("rb") as pdf:
                    task = client.post("/api/tasks", data={"metadata": '{"title":"范围测试"}'}, files=[
                        ("new_pdf", (path.name, pdf, "application/pdf")),
                    ])
                    self.assertEqual(task.status_code, 201)
                    task_path = "/api/tasks/" + task.json()["id"]
                    details = client.get(task_path).json()
                    self.assertEqual(details["status"], "failed")
                    self.assertIn("超出", details["progress"])
                    self.assertEqual(client.get(task_path + "/changes").json(), [])

    def test_automatic_side_impact_keeps_test_and_rating_in_scope(self):
        paths = [
            ("old_pdf", SAMPLES / "2023" / f"车内乘员安全指数-侧面碰撞{group}规程（2023版）.pdf")
            for group in ("试验", "评价")
        ] + [("new_pdf", sample_files()[-1][1])]
        with TestClient(app) as client, ExitStack() as inputs:
            metadata = {"title": "侧碰试验与评价对照", "scope": "side_impact"}
            files = [(role, (path.name, inputs.enter_context(path.open("rb")))) for role, path in paths]
            fixture = load_workbook(PHOTO_FIXTURE)
            fixture["CIASI"]["C9"] = "AC-MDB"
            workbook_input = io.BytesIO()
            fixture.save(workbook_input)
            fixture.close()
            files.append(("workbook", ("侧碰工况格式样例.xlsx", workbook_input.getvalue())))
            response = client.post("/api/tasks", data={"metadata": json.dumps(metadata)}, files=files)
            self.assertEqual(response.status_code, 201, response.text)
            base = "/api/tasks/" + response.json()["id"]
            task = client.get(base).json()
            self.assertEqual(task["status"], "ready", task["progress"])
            self.assertEqual(task["condition"], "侧面碰撞")
            items = client.get(base + "/changes").json()
            self.assertEqual({item["group"] for item in items}, {"side_test", "side_rating"})
            for item in items:
                if source := item["new"]:
                    if item["group"] == "side_test":
                        self.assertTrue(source["number"].startswith("F."), source)
                        self.assertTrue(158 <= source["page"] <= source["end_page"] <= 170, source)
                    else:
                        self.assertTrue(source["number"] == "4.3" or source["number"].startswith("4.3."), source)
                        self.assertTrue(64 <= source["page"] <= source["end_page"] <= 71, source)
            overall = next(item["new"] for item in items if item["new"] and item["new"]["number"] == "4.3.5")
            self.assertEqual((overall["page"], overall["end_page"]), (70, 71))
            self.assertIn("总体等级界限值", overall["text"])
            self.assertNotIn("翻滚保护评价", overall["text"])
            speed = next(item for item in items if item["topic"] == "侧面碰撞试验速度")
            self.assertEqual((speed["old"]["number"], speed["old"]["page"]), ("6.3", 13))
            self.assertEqual((speed["new"]["number"], speed["new"]["page"]), ("F.6.3", 165))
            self.assertEqual((speed["kind"], speed["status"]), ("modified", "pending"))
            self.assertEqual(speed["fields"], [{
                "name": "侧面碰撞试验速度", "old": "50", "new": "60", "unit": "km/h",
                "old_tolerance": "±1 km/h", "new_tolerance": "±1 km/h", "condition": "AC-MDB 驾驶员侧碰撞",
            }])
            self.assertEqual(client.post(base + "/exports/conditions").status_code, 422)
            draft = client.post(base + "/exports/brief")
            self.assertEqual(draft.status_code, 200)
            presentation = Presentation(io.BytesIO(draft.content))
            self.assertTrue(any(shape.has_table for slide in presentation.slides for shape in slide.shapes))
            update = {key: speed[key] for key in ("kind", "topic", "fields", "revision")}
            update.update(status="approved", review_note="侧碰速度证据回归")
            saved = client.patch(f"{base}/changes/{speed['id']}", json=update)
            self.assertEqual(saved.status_code, 200, saved.text)
            suggestions = client.post(base + "/exports/conditions")
            self.assertEqual(suggestions.status_code, 200, suggestions.text[:240])
            workbook = load_workbook(io.BytesIO(suggestions.content), read_only=True)
            try:
                row = list(workbook.active.values)[1]
                self.assertEqual(row[3:10], ("侧面碰撞试验速度", "50", "60", "km/h", "±1 km/h", "±1 km/h", "AC-MDB 驾驶员侧碰撞"))
                self.assertEqual(row[14], "CIASI!L9")
            finally:
                workbook.close()

            wrong = sample_files()[0][1]
            mismatch = client.post("/api/tasks", data={"metadata": json.dumps(metadata)},
                                   files=[("new_pdf", (wrong.name, inputs.enter_context(wrong.open("rb"))))])
            self.assertEqual(mismatch.status_code, 201, mismatch.text)
            invalid = client.get("/api/tasks/" + mismatch.json()["id"]).json()
            self.assertEqual(invalid["status"], "failed")
            self.assertIn("侧面碰撞 范围", invalid["progress"])

    def test_side_impact_manual_scope_with_combined_new_pdf(self):
        _, new = sample_files()[-1]
        old = next((SAMPLES / "2023").glob("*侧面碰撞试验规程*"))
        metadata = {
            "title": "侧面碰撞试验规程验证", "condition": "侧面碰撞", "scope": "manual",
            "new_version": "2026", "old_version": "2023", "old_pages": "4-22", "new_pages": "158-170",
        }
        with TestClient(app) as client, old.open("rb") as old_pdf, new.open("rb") as new_pdf:
            response = client.post("/api/tasks", data={"metadata": json.dumps(metadata)}, files=[
                ("old_pdf", (old.name, old_pdf, "application/pdf")),
                ("new_pdf", (new.name, new_pdf, "application/pdf")),
            ])
            self.assertEqual(response.status_code, 201)
            task_path = "/api/tasks/" + response.json()["id"]
            task = client.get(task_path).json()
            self.assertEqual(task["status"], "ready", task["progress"])
            items = client.get(task_path + "/changes").json()
            self.assertTrue(any(item["old"] and item["new"] for item in items))
            self.assertTrue(all(158 <= item["new"]["page"] <= item["new"]["end_page"] <= 170 for item in items if item["new"]))


if __name__ == "__main__":
    unittest.main()
