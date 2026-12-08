import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest import candidates  # noqa: E402
from digest.agreements import match_name, normalize_items  # noqa: E402
from digest.clean import is_noise, normalize, to_turns  # noqa: E402
from digest.loader import Chunk  # noqa: E402
from digest.timecalc import merge_intervals, total_ms  # noqa: E402


class TimeTests(unittest.TestCase):
    def test_merge_overlap_and_touch(self):
        self.assertEqual(merge_intervals([(5, 8), (0, 3), (3, 4), (7, 10), (20, 21)]),
                         [(0, 4), (5, 10), (20, 21)])

    def test_total(self):
        self.assertEqual(total_ms([(0, 10), (5, 15), (30, 40)]), 25)
        self.assertEqual(total_ms([]), 0)


class CleanTests(unittest.TestCase):
    def test_fillers(self):
        self.assertEqual(normalize("Э-э-, Зайцев отвечает за этот пилот."), "Зайцев отвечает за этот пилот.")
        self.assertEqual(normalize("ну, инструкция, да? МХмм."), "инструкция, да?")
        self.assertNotIn("э-э", normalize("в рамках, э-э, даже дизайна").lower())

    def test_noise(self):
        for t in ["", ".", "а.", "н.", "Мм."]:
            self.assertTrue(is_noise(t), t)
        self.assertFalse(is_noise("Понятно."))

    def test_turn_merge(self):
        ch = [Chunk("A", 0, "Привет"), Chunk("A", 5000, "как дела"), Chunk("B", 6000, "."),
              Chunk("A", 60000, "ещё"), Chunk("B", 61000, "Норм")]
        turns = to_turns(ch)
        self.assertEqual([t.speaker for t in turns], ["A", "A", "B"])
        self.assertEqual(turns[0].text, "Привет как дела")


class NameTests(unittest.TestCase):
    P = ["Олег Синицын", "Борис Лысенко", "Андрей Козлов", "Андрей Морозов"]

    def test_exact_and_case(self):
        self.assertEqual(match_name("олег синицын", self.P), "Олег Синицын")

    def test_declension_surname(self):
        self.assertEqual(match_name("Лысенко", self.P), "Борис Лысенко")
        self.assertEqual(match_name("Олегу", self.P), "Олег Синицын")
        self.assertEqual(match_name("Козлову", self.P), "Андрей Козлов")

    def test_ambiguous_first_name(self):
        self.assertIsNone(match_name("Андрей", self.P))

    def test_unknown(self):
        self.assertIsNone(match_name("Зайцев", self.P))


class CandidateTests(unittest.TestCase):
    def test_windows(self):
        texts = ["привет", "как погода", "обсуждаем архитектуру", "ну такое", "сложно",
                 "окей, я пришлю доку к пятнице", "спасибо", "дальше", "ещё", "и ещё",
                 "что-то", "болтаем", "болтаем", "болтаем", "болтаем", "болтаем",
                 "болтаем", "болтаем", "болтаем", "болтаем", "пока"]
        turns = to_turns([Chunk("A" if i % 2 else "B", i * 30000, t) for i, t in enumerate(texts)])
        self.assertIn(5, candidates.hits(turns))
        wins = candidates.windows(turns, tail=3)
        self.assertEqual(wins[0], (4, 7))
        self.assertEqual(wins[-1][1], len(turns) - 1)


class NormalizeItemsTests(unittest.TestCase):
    def test_dedup_and_dates(self):
        class M:
            participants = ["Олег Синицын", "Борис Лысенко"]
        items = [{"what": "Прислать документацию Борису", "owner": "Олег", "counterparty": "Борис",
                  "deadline_date": "2026-12-05"},
                 {"what": "Прислать документацию Борису.", "owner": "Олег"},
                 {"what": "Узнать у Зайцева про пилот", "owner": "Лысенко", "deadline_date": "к пятнице"},
                 {"what": ""}]
        out = normalize_items(items, M)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["owner"], "Олег Синицын")
        self.assertEqual(out[0]["counterparty"], "Борис Лысенко")
        self.assertEqual(out[1]["deadline_date"], "")


if __name__ == "__main__":
    unittest.main()


class VersionTests(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        from digest import llm
        from digest.loader import load_meeting
        self.tmp = tempfile.mkdtemp()
        self.cache = os.path.join(self.tmp, "cache")
        path = os.path.join(self.tmp, "m1.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for i, (n, t) in enumerate([("Олег Синицын", "Я пришлю спеку к пятнице"), ("Борис Лысенко", "Договорились"),
                                        ("Олег Синицын", "Отлично, итого делаю я")]):
                fh.write(json.dumps({"name": n, "at": 1796000000000 + i * 40000, "text": t}, ensure_ascii=False) + "\n")
        self.m = load_meeting(path)
        self.calls = 0

        def fake_chat(cfg, messages, json_mode=True, retries=2):
            self.calls += 1
            return json.dumps({"agreements": [{"what": f"Прислать спеку #{self.calls}", "owner": "Олег"}]},
                              ensure_ascii=False)
        self._orig = llm.chat
        llm.chat = fake_chat

    def tearDown(self):
        import shutil
        from digest import llm
        llm.chat = self._orig
        shutil.rmtree(self.tmp)

    def test_versions_flow(self):
        import time
        from digest import agreements as ag
        cfg = {"model": "m-a", "name": "A"}
        ag.process_meeting(self.m, cfg, self.cache)
        ag.process_meeting(self.m, cfg, self.cache)            # из кеша, без запроса
        self.assertEqual(self.calls, 1)
        time.sleep(0.01)
        ag.process_meeting(self.m, cfg, self.cache, force=True)  # новая версия, старая остаётся
        v = ag.versions(self.m, cfg, self.cache)
        self.assertEqual(len(v["versions"]), 2)
        first, second = v["versions"]
        self.assertEqual(v["shown"], second["run_id"])
        # закрепить старую
        ag.select_version(self.cache, self.m.id, first["run_id"])
        col = ag.collect([self.m], cfg, self.cache)
        self.assertEqual(col["items"][0]["what"], "Прислать спеку #1")
        self.assertTrue(col["items"][0]["pinned"])
        self.assertEqual((col["items"][0]["version_n"], col["items"][0]["versions_total"]), (1, 2))
        # удалить закреплённую — снова показывается последняя
        self.assertTrue(ag.delete_version(self.cache, first["run_id"]))
        col = ag.collect([self.m], cfg, self.cache)
        self.assertEqual(col["items"][0]["what"], "Прислать спеку #2")
        self.assertFalse(ag.delete_version(self.cache, "../../etc/passwd"))


class TitleSummaryTests(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        from digest import llm
        from digest.loader import load_meeting
        self.tmp = tempfile.mkdtemp()
        self.cache = os.path.join(self.tmp, "cache")
        self.ms = []
        topics = [["госключ", "конвейер", "пилот"], ["автотесты", "дженкинс", "регресс"], ["доверенность", "реестр", "выпуск"]]
        for k, words in enumerate(topics):
            path = os.path.join(self.tmp, f"m{k}.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                for i in range(12):
                    w = words[i % 3]
                    fh.write(json.dumps({"name": ["Олег Синицын", "Борис Лысенко"][i % 2], "at": 1796000000000 + k * 10**7 + i * 30000,
                                         "text": f"Обсуждаем {w} сегодня, давай {w} посмотрим и проверим релиз"},
                                        ensure_ascii=False) + "\n")
            self.ms.append(load_meeting(path))
        self.calls = []

        def fake_chat(cfg, messages, json_mode=True, retries=2):
            self.calls.append(messages[0]["content"][:20])
            if "notes" in messages[0]["content"]:
                return json.dumps({"notes": ["часть"]})
            return json.dumps({"title": "Пилот конвейера.", "summary": "Обсудили пилот.",
                               "topics": [{"title": "Пилот", "points": ["a", ""]}, {"title": ""}],
                               "decisions": ["Идём в пилот"], "open_questions": []}, ensure_ascii=False)
        self._orig = llm.chat
        llm.chat = fake_chat

    def tearDown(self):
        import shutil
        from digest import llm
        llm.chat = self._orig
        shutil.rmtree(self.tmp)

    def test_auto_titles_pick_topic_words(self):
        from digest.titles import auto_titles
        t = auto_titles(self.ms)
        self.assertIn("госключ", t[self.ms[0].id].lower())
        self.assertIn("дженкинс", t[self.ms[1].id].lower())
        self.assertNotIn("иван", t[self.ms[0].id].lower())

    def test_title_priority(self):
        from digest import summary, titles
        m = self.ms[0]
        auto = titles.auto_titles(self.ms)
        titles.apply_titles(self.ms, auto, {}, {})
        self.assertEqual(m.title_source, "auto")
        res = summary.generate(m, {"model": "x", "max_chars": 24000}, self.cache)
        self.assertEqual(res["title"], "Пилот конвейера")
        self.assertEqual(res["topics"], [{"title": "Пилот", "points": ["a"]}])
        titles.apply_titles(self.ms, auto, summary.llm_titles(self.cache), titles.load_user_titles(self.cache))
        self.assertEqual((m.title, m.title_source), ("Пилот конвейера", "llm"))
        titles.set_user_title(self.cache, m.id, "  Моё   название ")
        titles.apply_titles(self.ms, auto, summary.llm_titles(self.cache), titles.load_user_titles(self.cache))
        self.assertEqual((m.title, m.title_source), ("Моё название", "user"))
        titles.set_user_title(self.cache, m.id, "")
        titles.apply_titles(self.ms, auto, summary.llm_titles(self.cache), titles.load_user_titles(self.cache))
        self.assertEqual(m.title_source, "llm")
        self.assertFalse(summary.latest(m, self.cache)["stale"])

    def test_map_reduce_for_long_meeting(self):
        from digest import summary
        res = summary.generate(self.ms[1], {"model": "x", "max_chars": 300}, self.cache)
        self.assertGreater(res["parts"], 1)
        self.assertEqual(res["requests"], res["parts"] + 1)



class BoardTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.cache = tempfile.mkdtemp()
        self.a = {"meeting": "m1", "what": "Прислать отчёт до пятницы", "owner": "Олег", "extra": "x"}
        self.b = {"meeting": "m2", "what": "Согласовать макет", "owner": "Пётр"}
        self.c = {"meeting": "m2", "what": "Завести стенд"}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.cache)

    def test_key_normalized(self):
        from digest.board import agreement_key
        self.assertEqual(agreement_key("m1", "Прислать отчёт!"), agreement_key("m1", "  прислать   отчет"))
        self.assertNotEqual(agreement_key("m1", "a"), agreement_key("m2", "a"))

    def test_add_idempotent_and_update(self):
        from digest import board
        c1 = board.add(self.cache, self.a)
        c2 = board.add(self.cache, dict(self.a, owner="другой"))
        self.assertEqual(c1["id"], c2["id"])
        data = board.load(self.cache)
        self.assertEqual(len(data["cards"]), 1)
        self.assertEqual(data["cards"][0]["column"], "new")
        self.assertNotIn("extra", data["cards"][0]["items"][0])
        board.update(self.cache, c1["id"], column="doing", task=True, task_ref=" JIRA-1 ", title=" Отчёт ")
        c = board.load(self.cache)["cards"][0]
        self.assertEqual((c["column"], c["task"], c["task_ref"], c["title"]), ("doing", True, "JIRA-1", "Отчёт"))
        with self.assertRaises(ValueError):
            board.update(self.cache, c1["id"], column="bad")
        self.assertIsNone(board.update(self.cache, "nope", column="done"))

    def test_group_merge_add_into_split(self):
        from digest import board
        ca = board.add(self.cache, self.a)
        cb = board.add(self.cache, self.b)
        board.update(self.cache, cb["id"], task=True, task_ref="T-7")
        dst = board.merge(self.cache, cb["id"], ca["id"])
        self.assertEqual([x["what"] for x in dst["items"]], [self.a["what"], self.b["what"]])
        self.assertEqual(dst["title"], self.a["what"])
        self.assertEqual((dst["task"], dst["task_ref"]), (True, "T-7"))
        self.assertEqual(len(board.load(self.cache)["cards"]), 1)
        # добавить третью прямо в задачу; повторно — не дублируется
        board.add(self.cache, self.c, ca["id"])
        board.add(self.cache, self.c, ca["id"])
        items = board.annotate([dict(self.a), dict(self.c)], board.load(self.cache))
        self.assertEqual({x["card_id"] for x in items}, {ca["id"]})
        self.assertEqual(items[1]["card_size"], 3)
        # вынести обратно
        new = board.split(self.cache, items[1]["key"])
        self.assertNotEqual(new["id"], ca["id"])
        data = board.load(self.cache)
        self.assertEqual(sorted(len(c["items"]) for c in data["cards"]), [1, 2])
        # переложить из одной задачи в другую
        board.add(self.cache, self.c, ca["id"])
        self.assertEqual([len(c["items"]) for c in board.load(self.cache)["cards"]], [3])
        with self.assertRaises(KeyError):
            board.add(self.cache, self.a, "nope")

    def test_remove_and_hide(self):
        from digest import board
        ca = board.add(self.cache, self.a)
        board.add(self.cache, self.b, ca["id"])
        items = board.annotate([dict(self.a), dict(self.b)], board.load(self.cache))
        self.assertEqual((items[0]["board_column"], items[0]["hidden"]), ("new", False))
        board.set_hidden(self.cache, items[1]["key"], True)  # одна договорённость неактуальна — уходит из задачи
        data = board.load(self.cache)
        self.assertEqual(len(data["cards"][0]["items"]), 1)
        self.assertTrue(board.remove(self.cache, ca["id"]))
        items = board.annotate([dict(self.a), dict(self.b)], board.load(self.cache))
        self.assertEqual([(x["board_column"], x["hidden"]) for x in items], [("", True), ("", True)])
        board.set_hidden(self.cache, items[0]["key"], False)
        self.assertFalse(board.annotate([dict(self.a)], board.load(self.cache))[0]["hidden"])

    def test_migrates_old_cards(self):
        import json
        from digest import board
        key = board.agreement_key("m1", self.a["what"])
        with open(os.path.join(self.cache, board.BOARD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"cards": [dict(self.a, key=key, column="doing", task=True, task_ref="X")], "hidden": {}}, fh)
        c = board.load(self.cache)["cards"][0]
        self.assertEqual((c["id"], c["column"], c["task_ref"], len(c["items"])), (key, "doing", "X", 1))
        self.assertEqual(board.annotate([dict(self.a)], board.load(self.cache))[0]["board_column"], "doing")
        self.assertTrue(board.update(self.cache, key, column="done"))

    def test_board_file_not_a_version(self):
        from digest import agreements, board
        board.add(self.cache, self.a)
        self.assertEqual(agreements.cache_index(self.cache), {})
