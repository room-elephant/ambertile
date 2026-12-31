"""The page in a real browser, with made-up sessions.

Needs Playwright and Google Chrome, and is skipped without them:
    pip install -r tests/requirements.txt
With REQUIRE_PAGE_TESTS=1, as in CI, a missing one fails the run instead. With PAGE_BROWSER=webkit
they run in WebKit, which is what the macOS app draws the page with:
    playwright install webkit
"""
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import mock_dashboard
import sessions
from plugin_paths import PLUGIN

WEBKIT = os.environ.get("PAGE_BROWSER") == "webkit"
REQUIRED = os.environ.get("REQUIRE_PAGE_TESTS") == "1"


def unavailable(reason):
    if REQUIRED:
        raise RuntimeError(reason + ", and REQUIRE_PAGE_TESTS is set")
    raise unittest.SkipTest(reason)


try:
    from playwright.sync_api import Error, expect, sync_playwright
except ImportError:
    unavailable("Playwright is not installed")

NOW = 1_800_000_000


def session(state, repo="repo", **kw):
    return dict({"short": "abcd1234", "sid": "", "pid": "", "cwd": "", "repo": repo, "branch": "main", "name": "",
                 "kind": "interactive", "state": state, "commands": [], "processes": [],
                 "compacting": False, "agents": [], "origin": "", "stop": "", "worktree": "",
                 "prompt": "", "ask": "", "need": "", "step": "", "failure": "", "ts": NOW - 60,
                 "turnTs": NOW - 90, "finishedTs": 0, "endedTs": 0, "pinned": False,
                 "cleanupTs": 0, "resume": ""}, **kw)


class TestPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        try:
            cls.browser = (playwright.webkit.launch() if WEBKIT
                           else playwright.chromium.launch(channel="chrome"))
        except Error as e:
            unavailable("The browser did not start: %s" % e.message.splitlines()[0])
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        shutil.copy(os.path.join(PLUGIN, "web", "index.html"), self.folder)
        context = self.browser.new_context(color_scheme="light")
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.page.clock.install(time=NOW)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(self.errors, []))

    def write(self, live=(), left=(), ended=(), theme="system"):
        data = {"page": "v1", "builtAt": NOW, "live": list(live), "left": list(left),
                "ended": list(ended), "keptHours": 24, "theme": theme}
        (self.folder / "sessions.js").write_text("window.SESSIONS = %s;\n" % json.dumps(data))

    def open(self, **kw):
        self.write(**kw)
        self.page.goto((self.folder / "index.html").as_uri())
        expect(self.page.locator("#updated")).not_to_be_empty()

    def resize(self, width):
        """Change the window, and wait for the sections to be in one column or two."""
        self.page.set_viewport_size({"width": width, "height": 800})
        expect(self.page.locator("main > #running-section")).to_have_count(int(width <= 960))

    def row(self, section="running"):
        return self.page.locator("#%s .row" % section)

    def names(self, section):
        return self.row(section).locator(".name").all_text_contents()

    def open_mock(self, scene):
        self.page.goto(mock_dashboard.build(
            self.folder, mock_dashboard.SCENES[scene], NOW).as_uri())
        expect(self.page.locator("#updated")).not_to_be_empty()

    def test_every_case_of_the_mock_dashboard_looks_right(self):
        self.open_mock("all")
        self.page.locator("#older").click()
        for case in mock_dashboard.CASES:
            with self.subTest(case.about):
                card = self.page.locator('#%s .row.%s[data-id="%s"]' % (
                    case.section, case.state, case.short))
                expect(card).to_have_count(1)
                expect(card.locator(".name")).to_contain_text(case.name or "Unnamed session")
                expect(card.locator(".repo")).to_have_text(case.repo)
                expect(card.locator(".branch")).to_have_text(case.branch)
                expect(card.locator(".origin")).to_have_text(case.place)
                expect(card.locator(".worktree")).to_have_text([case.worktree] if case.worktree else [])
                expect(card.locator(".ask")).to_have_text([case.ask] if case.ask else [])
                if case.section == "running":
                    expect(card.locator(".step")).to_have_text(case.step)
                else:
                    expect(card.locator(".line")).to_have_text([case.line] if case.line else [])
                expect(card.locator(".failure")).to_have_text([case.failure] if case.failure else [])
                expect(card.locator(".expiry")).to_have_text([case.expiry] if case.expiry else [])
                expect(card.locator(".since .pin-mark")).to_have_count(int(case.pinned))
                expect(card.locator(".tasks li")).to_have_text(case.tasks)
                expect(card.locator("button")).to_have_text(case.buttons)
                expect(card.locator(".id")).to_have_text([case.short] if case.shows_id else [])
        expect(self.page.locator("#needs:empty, section[hidden]")).to_have_count(0)

    def test_the_made_up_sessions_have_the_fields_of_real_ones(self):
        self.assertEqual(set(session("idle")), set(sessions.session_view({"state": "idle"})))

    def test_other_mock_dashboards(self):
        self.open_mock("typical")
        expect(self.page.locator("#headline")).to_have_text("2 sessions need you")
        expect(self.page.locator("section[hidden]")).to_have_count(0)
        self.open_mock("still")
        expect(self.page.locator("#running-section, #left-section")).to_have_count(2)
        for section in ("running", "left"):
            expect(self.page.locator("#%s-section" % section)).to_be_hidden()
        expect(self.row("idle").first).to_be_visible()
        self.open_mock("morning")
        expect(self.page.locator("#headline")).to_have_text("Nothing needs you")
        expect(self.row("ended")).to_have_count(7)      # however long ago they ended
        self.open_mock("empty")
        expect(self.page.locator("#headline")).to_have_text("No sessions running")

    def test_sessions_are_grouped_by_state(self):
        self.open(live=[
            session("idle", name="i"), session("running", "b", name="r-b", ts=NOW),
            session("running", "a", name="r-a"), session("asked", name="a-old", ts=NOW - 90),
            session("asked", name="a-new"), session("waiting", name="w", ts=NOW - 900)],
            left=[session("idle", name="l")], ended=[session("ended", name="e")])
        self.assertEqual({s: self.names(s) for s in ("needs", "running", "idle", "left", "ended")},
                         {"needs": ["w", "a-new", "a-old"], "running": ["r-a", "r-b"],
                          "idle": ["i"], "left": ["l"], "ended": ["e"]})

    def test_order_does_not_depend_on_the_mix_of_states(self):
        states = ("waiting", "asked", "running", "idle")
        # Repos in the opposite order of the times, so that one rule can't pass for the other.
        mix = [session(states[i * 7 % 4], "repo%02d" % i, name="s%02d" % i, ts=NOW - 10 * (i * 5 % 12))
               for i in range(12)]
        def names(state, key):
            return [s["name"] for s in sorted((s for s in mix if s["state"] == state), key=key)]
        def newest(s):
            return -s["ts"]
        needs = names("waiting", newest) + names("asked", newest)
        running, idle = names("running", lambda s: s["repo"]), names("idle", newest)
        for turn in range(12):
            with self.subTest(turn=turn):
                some = mix[turn:] + mix[:turn]
                self.open(live=some, left=[dict(s, stop="x", name="left " + s["name"]) for s in some])
                self.assertEqual([self.names(s) for s in ("needs", "running", "idle", "left")],
                                 [needs, running, idle,
                                  ["left " + n for n in needs + running + idle]])

    def test_ended_section_says_how_long_they_are_kept(self):
        self.open(ended=[session("ended")])
        expect(self.page.locator("#kept")).to_have_text("You can resume these for 24 hours.")

    def test_only_left_running_sessions_are_not_called_none(self):
        self.open(left=[session("idle", stop="x")])
        expect(self.page.locator("h1")).to_have_text("Nothing needs you")

    def test_headline_lines_up_with_the_cards(self):
        self.open(live=[session("asked")])
        for width in (360, 600, 760, 761, 1280, 1600):
            with self.subTest(width=width):
                self.resize(width)
                h1, card, bar = (self.page.locator(q).bounding_box()["x"]
                                 for q in ("h1", "#needs .row", ".bar strong"))
                self.assertAlmostEqual(h1, card, delta=.5)
                self.assertAlmostEqual(bar, card, delta=.5)

    def test_headline_title_and_icon_say_whether_the_user_is_needed(self):
        icons = set()
        for live, headline, title in (
                ([], "No sessions running", "Ambertile"),
                (["running", "running", "idle"], "Nothing needs you", "Ambertile"),
                (["asked"], "1 session needs you", "(1) Ambertile"),
                (["asked", "waiting", "idle"], "2 sessions need you", "(2) Ambertile")):
            with self.subTest(live=live):
                self.open(live=[session(s) for s in live])
                expect(self.page.locator("h1")).to_have_text(headline)
                expect(self.page.locator("#summary")).to_be_visible(visible=not live)
                expect(self.page).to_have_title(title)
                icons.add(self.page.locator("#icon").get_attribute("href"))
        self.assertEqual(len(icons), 3)          # nothing, a question, blocked

    def test_empty_sections_are_hidden(self):
        self.open()
        for section in ("running", "idle", "left", "ended"):
            expect(self.page.locator("#%s-section" % section)).to_be_hidden()
        self.open(live=[session("running"), session("idle")], left=[session("idle")],
                  ended=[session("ended")])
        for section in ("running", "idle", "left", "ended"):
            expect(self.page.locator("#%s-section" % section)).to_be_visible()

    def test_row_says_where_a_session_is_and_since_when(self):
        self.open(live=[
            session("waiting", "api", name="Fix it", branch="fix", origin="iTerm", ts=NOW - 300),
            session("asked", ts=NOW - 7200), session("running", ts=NOW - 5), session("idle", ts=0)],
            ended=[session("ended", endedTs=NOW - 180_000)])
        row = self.row("needs").first
        for part, text in (("name", "Fix it"), ("repo", "api"), ("branch", "fix"),
                           ("origin", "iTerm")):
            expect(row.locator("." + part)).to_have_text(text)
        expect(row.locator(".worktree")).to_have_count(0)
        self.assertEqual({s: self.row(s).locator(".since").all_text_contents()
                          for s in ("needs", "running", "idle", "ended")},
                         {"needs": ["Waiting 5m", "Asked you 2h ago"],
                          "running": ["Time on this turn 2m"],
                          "idle": ["Last active "], "ended": ["Ended 2d"]})

    def test_every_section_says_where_a_session_is(self):
        place = dict(branch="fix", worktree="api-fix", origin="iTerm")
        self.open(live=[session(s, "api", **place) for s in ("waiting", "running", "idle")],
                  left=[session("idle", "api", stop="x", **place)],
                  ended=[session("ended", "api", **place)])
        for section in ("needs", "running", "idle", "left", "ended"):
            with self.subTest(section=section):
                for part, text in (("repo", "api"), ("branch", "fix"), ("worktree", "api-fix"),
                                   ("origin", "iTerm, tab closed" if section == "left" else "iTerm")):
                    expect(self.row(section).locator("." + part)).to_have_text(text)
                    expect(self.row(section).locator("." + part)).to_be_visible()
                expect(self.row(section).locator(".at svg")).to_have_count(2)

    def test_failed_turn_says_why_but_does_not_ask_for_the_user(self):
        failed = dict(failure="server error", prompt="fix it")
        self.open(live=[session("idle", **failed)], left=[session("idle", stop="x", **failed)])
        for section in ("idle", "left"):
            expect(self.row(section).locator(".failure")).to_have_text("Stopped: server error")
            expect(self.row(section).locator(".line")).to_have_text("You: fix it")
        expect(self.page.locator("h1")).to_have_text("Nothing needs you")
        self.page.locator("#filter").fill("server")
        expect(self.page.locator(".row")).to_have_count(2)

    def test_card_says_what_it_needs(self):
        self.open(live=[
            session("waiting", ask="Run the tests", need="Needs your permission", prompt="p"),
            session("asked", ask="Shall I?", prompt="fix it", ts=NOW - 10),
            session("asked", prompt="old", ts=NOW - 20)])
        self.assertEqual(self.page.locator(".ask").all_text_contents(),
                         ["Run the tests", "Shall I?", "Open it to see what it needs"])
        self.assertEqual(self.page.locator("#needs .line").all_text_contents(),
                         ["Needs your permission", "You: fix it", "You: old"])
        for words in ("shall", "permission"):
            self.page.locator("#filter").fill(words)
            expect(self.page.locator(".row")).to_have_count(1)

    def test_left_running_session_says_its_state_and_question(self):
        self.open(left=[
            session("waiting", short="1", ask="Run the tests", need="Needs your permission", stop="x"),
            session("asked", short="2", ask="Shall I?", prompt="fix it", stop="x"),
            session("running", short="3", step="Run the linter", prompt="lint", stop="x"),
            session("idle", short="4", prompt="done", stop="x")])
        self.assertEqual(self.row("left").locator(".since").all_text_contents(),
                         ["Waiting 1m", "Asked you 1m ago", "Running 2m", "Idle 1m"])
        self.assertEqual(self.row("left").locator(".ask").all_text_contents(),
                         ["Run the tests", "Shall I?"])
        self.assertEqual(self.row("left").locator(".line, .step").all_text_contents(),
                         ["Needs your permission", "You: fix it", "Run the linter", "You: done"])

    def test_long_name_does_not_hide_the_id_or_the_note(self):
        self.open(live=[session("running", name="a long name " * 20, short=short, kind="bg")
                        for short in ("1", "2")])
        for card in self.row().all():
            name = card.locator(".name").bounding_box()
            self.assertLess(card.locator(".title").bounding_box()["height"], 45)     # two lines
            for part in (".id", ".note"):
                box = card.locator(part).bounding_box()
                self.assertLessEqual(box["y"] + box["height"], name["y"] + name["height"] + 1)

    def test_only_the_changed_card_is_drawn_again(self):
        one, two = (session("ended", name=n, short=n, resume=n, endedTs=NOW - 60 * i)
                    for i, n in enumerate(("one", "two"), 1))
        self.open(live=[session("idle")], ended=[one, two])
        self.page.evaluate("document.querySelectorAll('#ended .row').forEach(r => r.mark = 1)")
        marks = "[...document.querySelectorAll('#ended .row')].map(r => [r.dataset.id, r.mark || 0])"
        focused = "document.activeElement.dataset.cmd || ''"
        self.row("ended").nth(1).locator("button").focus()
        steps = (       # new first, changed itself, moved to the front
            ([session("ended", name="new", short="new", resume="new", endedTs=NOW), one, two],
             [["new", 0], ["one", 1], ["two", 1]]),
            ([one, dict(two, prompt="more")], [["one", 1], ["two", 0]]),
            ([one, dict(two, prompt="more", endedTs=NOW)], [["two", 0], ["one", 1]]))
        for ended, expected in steps:
            with self.subTest(expected=expected):
                self.write(live=[session("waiting")], ended=ended)
                self.page.clock.run_for(2_500)
                self.page.wait_for_function("e => JSON.stringify(%s) === e" % marks,
                                            arg=json.dumps(expected, separators=(",", ":")))
                self.assertEqual(self.page.evaluate(focused), "two")

    def test_id_shows_only_when_the_title_and_repo_are_not_enough(self):
        self.open(live=[session("running", name="same"), session("idle", "other", name="same")],
                  ended=[session("ended", short="11111111"), session("ended", short="22222222")])
        expect(self.row("running").locator(".id")).to_have_count(0)
        expect(self.row("idle").locator(".id")).to_have_count(0)
        self.assertEqual(self.names("ended"),
                         ["Unnamed session11111111", "Unnamed session22222222"])

    def test_notes_show_only_when_they_apply(self):
        self.open(live=[session("idle")])
        expect(self.page.locator(".note, .tasks, .row button")).to_have_count(0)
        self.open(live=[session("idle", kind="bg")])
        self.assertEqual(self.page.locator(".note").all_text_contents(), ["Background agent"])

    def test_compacting_has_no_mark_and_comes_first(self):
        self.open(live=[session("asked", compacting=True, agents=["Fix the lock"],
                                commands=["Serve the docs"])])
        self.assertEqual(self.page.locator(".tasks .desc").all_text_contents(),
                         ["Compacting the conversation", "Fix the lock", "Serve the docs"])
        expect(self.page.locator(".note")).to_have_count(0)
        expect(self.page.locator(".compacting .art, .compacting .cursor")).to_have_count(0)
        item, text = (self.page.locator(q).first.bounding_box() for q in (".compacting", ".compacting .desc"))
        self.assertAlmostEqual(text["x"], item["x"], delta=1)            # no room kept for a mark

    def test_background_command_is_hard_to_miss(self):
        self.open(live=[session("idle", commands=["Serve the docs"], agents=["Waiting subagent"])])
        items = self.page.locator(".tasks li")
        # The word is for screen readers: the mark says it on the screen.
        self.assertEqual(items.all_text_contents(),
                         ["Subagent: Waiting subagent", "Command: Serve the docs"])
        self.assertEqual(items.locator(".sr-only").first.bounding_box()["width"], 1)
        self.page.locator("#filter").fill("docs")
        expect(self.page.locator(".row")).to_have_count(1)
        self.page.locator("#filter").fill("")
        # Not a tile, as it isn't a Claude: a cursor that blinks, though the session is idle
        # and the subagent's tile is still.
        expect(self.page.locator(".command .tile")).to_have_count(0)
        expect(self.page.locator(".agent .tile.moving")).to_have_count(0)
        shown = """getComputedStyle(document.querySelector(".cursor"), "::before").visibility"""
        seen = set()
        for _ in range(4):
            self.page.clock.run_for(550)
            seen.add(self.page.evaluate(shown))
        self.assertEqual(seen, {"visible", "hidden"})
        # Still, and shown, with reduced motion.
        self.page.evaluate("window.still = matchMedia('(prefers-reduced-motion: reduce)')")
        self.page.emulate_media(reduced_motion="reduce")
        self.page.wait_for_function("window.still.matches")     # WebKit takes a moment
        for _ in range(3):
            self.page.clock.run_for(550)
            self.assertEqual(self.page.evaluate(shown), "visible")

    def test_subagents_and_commands_look_alike(self):
        self.open(live=[session("running", agents=["Fix the lock"], commands=["Serve the docs"])])
        looks = self.page.evaluate("""Array.from(document.querySelectorAll(".tasks li"), li => {
            const box = getComputedStyle(li), text = li.querySelector(".desc");
            return [box.backgroundColor, box.padding, li.getBoundingClientRect().height,
                    text.getBoundingClientRect().left - li.getBoundingClientRect().left];
        })""")
        self.assertEqual(looks[0], looks[1])

    def test_every_subagent_is_listed(self):
        agents = ["a%d" % i for i in range(8)]
        self.open(live=[session("running", agents=agents)])
        self.assertEqual(self.page.locator(".agent .desc").all_text_contents(), agents)

    def test_finished_subagent_disappears_at_the_next_refresh(self):
        self.open(live=[session("running", agents=["Fix the lock"])])
        self.write(live=[session("running")])
        expect(self.page.locator(".agent .desc")).to_have_text("Fix the lock")
        self.page.clock.run_for(10_000)
        expect(self.page.locator(".tasks")).to_have_count(0)
        expect(self.row()).to_have_count(1)

    def test_only_running_sessions_move(self):
        self.open(live=[session("waiting", agents=["Fix the lock"]), session("running"),
                        session("idle")], ended=[session("ended")])
        for section, moving in (("needs", 0), ("running", 4), ("idle", 0), ("ended", 0)):
            with self.subTest(section=section):
                expect(self.row(section).locator(".tile.moving")).to_have_count(moving)
        spins = """Array.from(document.querySelectorAll("#running > .row > .art > .tile"),
                              t => t.style.getPropertyValue("--spin"))"""
        turned, after = [], self.page.evaluate(spins)
        for _ in range(4):                        # a whole cycle
            before = after
            self.page.clock.run_for(2_500)
            after = self.page.evaluate(spins)
            turned.append(sum(a != b for a, b in zip(before, after)))
        self.assertEqual(turned, [1, 1, 1, 1])    # many at once would cost too much
        self.write(live=[session("running", ts=NOW)])
        self.page.evaluate("document.querySelector('#running .row').dataset.old = 1")
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.locator("[data-old]")).to_have_count(0)
        self.assertEqual(self.page.evaluate(spins), after)     # a redrawn card doesn't jump

    def test_subagent_tiles_turn_every_time(self):
        agents = ["agent %d" % i for i in range(40)]
        self.open(live=[session("running", agents=agents)])
        tiles = """Array.from(document.querySelectorAll(".agent .tile"), t =>
            [t.className, t.style.getPropertyValue("--spin")])"""
        before = self.page.evaluate(tiles)
        self.assertEqual(len(before), 40)
        for look, _ in before:
            self.assertEqual(look, "tile quarter moving")    # a dot looks the same when turned
        self.page.clock.run_for(2_500)
        after = self.page.evaluate(tiles)
        for old, new in zip(before, after):
            self.assertEqual(old[0], new[0])
            self.assertNotEqual(old[1], new[1])
        # One that finishes leaves the others as they were.
        self.write(live=[session("running", agents=agents[1:])])
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.locator(".agent .tile")).to_have_count(39)
        self.assertEqual(self.page.evaluate(tiles), after[1:])

    def test_nothing_turns_with_reduced_motion_or_in_a_hidden_tab(self):
        spins = """Array.from(document.querySelectorAll(".tile"),
                              t => t.style.getPropertyValue("--spin"))"""
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                self.page.emulate_media(reduced_motion="no-preference" if hidden else "reduce")
                self.open(live=[session("running", agents=["Fix the lock"])])
                if hidden:
                    self.page.evaluate("""Object.defineProperty(document, "visibilityState",
                                                                {value: "hidden"})""")
                before = self.page.evaluate(spins)
                self.page.clock.run_for(40_000)
                self.assertEqual(self.page.evaluate(spins), before)

    def test_repos_have_their_own_colours(self):
        repos = ["repo%d" % i for i in range(10)]
        self.open(live=[session("idle", r) for r in repos + repos])
        colours = self.page.evaluate("""Array.from(document.querySelectorAll("#idle .row"), r =>
            [r.querySelector(".repo").textContent,
             r.querySelector(".art").style.getPropertyValue("--c")])""")
        by_repo = {}
        for repo, colour in colours:
            by_repo.setdefault(repo, set()).add(colour)
        self.assertEqual({len(c) for c in by_repo.values()}, {1})
        self.assertEqual(len(set.union(*by_repo.values())), 10)

    def ended(self, hours, repo="repo", **kw):
        name = kw.pop("name", "%s-%s" % (repo, hours))
        return session("ended", repo, name=name, endedTs=NOW - int(hours * 3600), **kw)

    def test_latest_eight_ended_sessions_show_and_the_rest_on_request(self):
        self.open(ended=[self.ended(h) for h in (3, 1, 2, *range(4, 12))])
        names = ["repo-%d" % h for h in range(1, 12)]
        older = self.page.locator("#older")
        self.assertEqual(self.names("ended"), names[:8])
        expect(self.page.locator("#n-ended")).to_have_text("11")
        expect(older).to_have_text("Show 3 older")
        expect(older).to_have_attribute("aria-expanded", "false")
        older.focus()
        self.page.keyboard.press("Enter")
        self.assertEqual(self.names("ended"), names)
        expect(older).to_have_text("Show fewer")
        expect(older).to_be_focused()
        # It stays open when the cards are drawn again.
        self.write(live=[session("running")], ended=[self.ended(h) for h in range(1, 12)])
        self.page.clock.run_for(10_000)
        expect(self.row()).to_have_count(1)
        self.assertEqual(self.names("ended"), names)
        older.click()
        self.assertEqual(self.names("ended"), names[:8])

    def test_nothing_to_open_with_eight_ended_sessions(self):
        self.open(ended=[self.ended(h) for h in range(1, 9)])
        expect(self.row("ended")).to_have_count(8)
        expect(self.page.locator("#older")).to_be_hidden()

    def test_filter_looks_through_the_older_sessions(self):
        self.open(ended=[self.ended(h, prompt="cart" if h > 9 else "") for h in range(1, 12)])
        self.page.locator("#filter").fill("cart")
        self.assertEqual(self.names("ended"), ["repo-10", "repo-11"])
        expect(self.page.locator("#n-ended")).to_have_text("2")
        expect(self.page.locator("#older")).to_be_hidden()
        self.page.locator("#filter").fill("")
        expect(self.row("ended")).to_have_count(8)
        self.page.locator("#filter").fill("zzz")
        expect(self.page.locator("#ended-section")).to_be_hidden()

    def test_filter_finds_sessions_in_every_section(self):
        self.open(live=[session("asked", "web", name="Pay button"), session("running", "api")],
                  ended=[self.ended(i, "web", prompt="old %d pay" % i) for i in range(7)])
        box = self.page.locator("#filter")
        self.page.keyboard.press("/")
        expect(box).to_be_focused()
        self.page.keyboard.type("PAY web")
        expect(self.row("needs")).to_have_count(1)
        expect(self.page.locator("#ended-section .row:visible")).to_have_count(7)
        expect(self.page.locator("#running-section")).to_be_hidden()
        self.page.clock.run_for(10_000)
        expect(self.row("running")).to_have_count(0)     # nor undone by a refresh
        box.fill("zzz")
        expect(self.page.locator("#no-match")).to_have_text("No session matches “zzz”.")
        expect(self.page.locator("h1")).to_have_text("1 session needs you")
        self.page.keyboard.press("Escape")
        expect(box).to_have_value("")
        expect(self.row("running")).to_have_count(1)

    def test_filter_ignores_a_kind_that_is_not_shown(self):
        self.open(live=[session("idle"), session("idle", kind="bg")])
        self.page.locator("#filter").fill("active")
        expect(self.page.locator(".row")).to_have_count(0)
        self.page.locator("#filter").fill("background")
        expect(self.row("idle")).to_have_count(1)

    def test_markup_from_a_session_is_shown_as_text(self):
        text = "<b>bold</b><img src=x onerror=alert(1)>"
        self.open(live=[session("running", text, branch=text, name=text, step=text, worktree=text,
                                origin=text, agents=[text], kind=text)])
        self.assertEqual(self.page.locator(".row b, .row img").count(), 0)
        for part in (".repo", ".branch", ".worktree", ".origin", ".step", ".agent .desc", ".note"):
            expect(self.page.locator(part)).to_have_text(text)
        self.open(live=[session("waiting", prompt=text, ask=text)])
        self.assertEqual(self.page.locator(".row b, .row img").count(), 0)
        expect(self.page.locator(".ask")).to_have_text(text)
        expect(self.page.locator(".line")).to_have_text("You: " + text)

    def test_text_that_runs_the_other_way_stays_in_its_place(self):
        hebrew = "\u05e9\u05dc\u05d5\u05dd!"
        self.open(live=[session("running", hebrew, name=hebrew, branch=hebrew, step=hebrew, agents=[hebrew],
                                origin="iTerm"), session("asked", hebrew, ask=hebrew, branch=hebrew, name=hebrew, prompt=hebrew)])
        for part in (".title", ".repo", ".branch", ".step", ".desc", ".ask", ".line"):
            expect(self.page.locator(part + " bdi").first).to_have_text(hebrew)
        repo, origin = (self.row().locator(part).bounding_box()["x"] for part in (".repo", ".origin"))
        self.assertLess(repo, origin)

    def test_a_session_that_cannot_be_drawn_leaves_the_others(self):
        good = dict(origin="iTerm", prompt="p")
        for missing in ("agents", "commands", "repo"):
            broken = session("idle", name="Broken", short="b")
            del broken[missing]
            with self.subTest(missing=missing):
                self.open(live=[broken, session("idle", name="Good", **good), session("running"),
                                session("running", "z")])
                self.assertIn("Good", self.names("idle"))
                expect(self.page.locator(".row")).to_have_count(4)
        self.open(live=[dict(session("idle", name="Broken"), agents=None), session("asked")])
        expect(self.row("idle")).to_contain_text("This session can\u2019t be shown.")
        expect(self.row("needs")).to_have_count(1)

    def test_a_repo_named_like_a_part_of_javascript(self):
        self.open(live=[session("idle", "__proto__", name="__proto__"), session("idle", "constructor")])
        self.assertEqual(len(set(self.colours().values())), 2)

    def colours(self):
        return dict(self.page.evaluate("""[...document.querySelectorAll("#idle .row")].map(r =>
            [r.querySelector(".repo").textContent, r.querySelector(".art").style.getPropertyValue("--c")])"""))

    def test_a_repo_keeps_its_colour_when_others_come_and_go(self):
        self.open(live=[session("idle", "repo%d" % i) for i in range(5, 10)])
        before = self.colours()
        self.write(live=[session("idle", "repo%d" % i) for i in range(1, 10)])
        self.page.clock.run_for(2_000)
        expect(self.row("idle")).to_have_count(9)
        after = self.colours()
        self.assertEqual({repo: after[repo] for repo in before}, before)
        self.assertEqual(len(set(after.values())), 9)

    def test_the_mosaic_is_as_tall_as_its_card_and_adds_nothing_to_it(self):
        self.open(live=[session("waiting", ask="Run it")])
        for width in (1280, 480):
            self.resize(width)
            card, body, mosaic = (self.page.locator("#needs " + part).bounding_box()
                                  for part in (".row", ".body", ".mosaic"))
            self.assertEqual(card["height"], body["height"])
            self.assertEqual(card["height"], mosaic["height"])
            self.assertAlmostEqual(body["x"] + body["width"], mosaic["x"], delta=1)

    def open_in_app(self, view="window", **kw):
        """As the macOS app does: no sessions.js, and the app passes the sessions."""
        self.page.add_init_script("""window.sent = []; window.webkit = {messageHandlers: {
            ambertile: {postMessage: m => window.sent.push(m)}}};""")
        self.requests = []
        self.page.on("request", lambda r: self.requests.append(r.url))
        if view == "panel":
            self.page.set_viewport_size({"width": 400, "height": 800})
        self.page.goto((self.folder / "index.html").as_uri() + "?view=" + view)
        self.show(**kw)

    def show(self, live=(), left=(), ended=(), kept=24, theme="system"):
        self.page.evaluate("data => window.ambertile.show(data)", {
            "builtAt": NOW, "live": list(live), "left": list(left), "ended": list(ended),
            "keptHours": kept, "theme": theme})

    def sent(self, key):
        return [m[key] for m in self.page.evaluate("window.sent") if key in m]

    def test_in_the_app_the_sessions_are_passed_in_and_never_loaded(self):
        for view in ("window", "panel"):
            with self.subTest(view):
                self.open_in_app(view, live=[session("idle")])
                time = self.row("idle").locator(".time")
                before = time.text_content()
                self.page.clock.run_for(120_000)
                expect(time).not_to_have_text(before)           # the ages still move
                self.show(live=[session("waiting")])
                expect(self.row("idle")).to_have_count(0)
                expect(self.page.locator("h1")).to_have_text("1 session needs you")
                self.assertEqual([r for r in self.requests if "sessions.js" in r], [])

    def test_in_the_app_a_session_with_a_tab_is_a_button(self):
        states = ("waiting", "asked", "running", "idle")
        for view in ("window", "panel"):
            with self.subTest(view):
                self.open_in_app(view, live=[session(s, sid="sid-" + s, short=s, name=s, origin="iTerm")
                                             for s in states]
                                 + [session("running", sid="bg", short="bg", kind="bg")],
                                 left=[session("idle", sid="left", origin="iTerm", stop="kill -9 1")],
                                 ended=[session("ended", sid="ended", origin="iTerm")])
                for state in states:
                    row = self.page.locator('button.row[data-id="%s"]' % state)
                    row.hover()
                    expect(row).to_have_attribute("aria-description", "Open in iTerm")
                    expect(row.locator(".go")).to_be_visible()
                    row.click()
                    expect(row).to_have_class(re.compile("opening"))
                    self.page.evaluate("sid => window.ambertile.opened(sid, 'tab')", "sid-" + state)
                    expect(row).not_to_have_class(re.compile("opening"))
                self.assertEqual(self.sent("open"), ["sid-" + s for s in states])
                expect(self.page.locator("button.row")).to_have_count(4)

    def test_in_the_app_pointing_at_a_session_moves_only_its_time(self):
        # The time slides aside for the pin, and nothing else moves.
        boxes = """() => Array.from(document.querySelectorAll("main *:not(.end, .end *, .head > .since, .head > .since *)"), e => {
            const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].join(); })"""
        for view, width in (("panel", 400), ("window", 1120), ("window", 480)):
            # Before the page opens, as it arranges itself for a new width only a moment later.
            self.page.set_viewport_size({"width": width, "height": 2000})
            self.open_in_app(view, live=[
                session(state, "a-repo-with-a-name", sid=state, short=state, origin="Android Studio",
                        name="A title that nearly fills the line it is on", branch="a-branch")
                for state in ("waiting", "asked", "running", "idle")])
            self.page.set_viewport_size({"width": width, "height": 2000})
            before = self.page.evaluate(boxes)
            # Without the pointer the time is at the edge, where the pin then shows, above the arrow.
            self.page.emulate_media(reduced_motion="reduce")
            for held in self.page.locator(".held").all():
                self.page.mouse.move(0, 0)
                time, arrow = (held.locator(c).bounding_box() for c in (".since", ".go svg"))
                self.assertAlmostEqual(time["x"] + time["width"], arrow["x"] + arrow["width"], delta=2)
                held.hover()
                pin, time, arrow = (held.locator(c).bounding_box() for c in (".pin svg", ".since", ".go svg"))
                self.assertGreaterEqual(pin["x"], time["x"] + time["width"])
                self.assertAlmostEqual(pin["x"], arrow["x"], delta=1)
                self.assertAlmostEqual(pin["y"] + pin["height"] / 2, time["y"] + time["height"] / 2, delta=2)
                self.assertLessEqual(pin["y"] + pin["height"], arrow["y"] + 2)
            for row in self.page.locator("button.row").all():
                with self.subTest(view=view, width=width, card=row.get_attribute("data-id")):
                    row.hover()
                    expect(row.locator(".go")).to_be_visible()
                    self.assertEqual(self.page.evaluate(boxes), before)
                    # In the same corner of every session, below the time, which stays.
                    arrow, place = (row.locator(c).bounding_box() for c in (".go", ".where"))
                    self.assertAlmostEqual(arrow["y"] + arrow["height"],
                                           place["y"] + place["height"], delta=1)
                    self.assertGreaterEqual(arrow["x"] + 1, max(
                        row.locator(".where > *").evaluate_all(
                            "all => all.map(e => e.getBoundingClientRect().right)")))
                    expect(row.locator(".since, .due").first).to_be_visible()
                    row.click()
                    self.assertEqual(self.page.evaluate(boxes), before)
                    self.page.evaluate("sid => window.ambertile.opened(sid, 'tab')",
                                       row.get_attribute("data-id"))

    def test_in_the_app_window_the_time_stays_beside_the_session(self):
        self.page.set_viewport_size({"width": 1120, "height": 2000})
        self.open_in_app("window", ended=[
            session("ended", "a-repo", sid="e", short="e", origin="iTerm", branch="main",
                    prompt="A prompt that is long enough to be cut " * 3, resume="claude --resume e")])
        self.page.wait_for_function("matchMedia('(min-width: 961px)').matches")
        time, title = (self.page.locator(".wide " + c).first.bounding_box() for c in (".end", ".name"))
        self.assertGreater(time["x"], title["x"] + title["width"])
        self.assertAlmostEqual(time["y"], title["y"], delta=2)

    def test_in_the_app_a_session_says_that_its_tab_was_not_found(self):
        idle = session("idle", sid="a", name="Title", origin="iTerm")
        self.open_in_app("panel", live=[idle])
        row = self.page.locator("button.row")
        row.click()
        self.page.evaluate("window.ambertile.opened('a', 'app')")
        expect(row.locator(".told")).to_have_text("Its tab wasn\u2019t found, so only iTerm was opened.")
        expect(self.page.locator("#say")).to_have_text("Its tab wasn\u2019t found, so only iTerm was opened.")
        self.show(live=[idle])
        expect(row.locator(".told")).to_be_visible()
        row.click()
        expect(row.locator(".told")).to_be_hidden()
        self.page.evaluate("window.ambertile.opened('a', 'denied')")
        expect(row.locator(".told")).to_contain_text("allow Ambertile to control iTerm")
        self.page.evaluate("window.ambertile.opened('a', 'none')")
        expect(row.locator(".told")).to_have_text("Couldn\u2019t open iTerm.")
        self.show(live=[dict(idle, state="running")])
        expect(row.locator(".told")).to_be_hidden()

    def test_in_the_app_only_the_buttons_have_tooltips(self):
        card = dict(origin="iTerm", prompt="fix it", branch="main", worktree="w", step="Run it")
        for view in ("window", "panel"):
            with self.subTest(view):
                self.open_in_app(view, live=[session(s, short=s, **card) for s in ("waiting", "running", "idle")],
                                 left=[session("idle", stop="x", resume="x", **card)])
                self.assertEqual(self.page.locator(".row[title], .row [title]").evaluate_all(
                    "all => all.map(e => e.textContent)"), ["Copy resume command", "Stop"])

    def test_in_the_app_a_session_without_a_terminal_can_be_stopped(self):
        for view in ("window", "panel"):
            for state, clicks in (("idle", 1), ("asked", 1), ("running", 2), ("waiting", 2)):
                with self.subTest(view=view, state=state):
                    left = session(state, sid="a", origin="iTerm", stop="kill -9 1", resume="x")
                    self.open_in_app(view, left=[left])
                    button = self.row("left").locator(".stop")
                    expect(button).to_have_text("Stop")
                    expect(self.row("left").locator(".copy-cmd")).to_have_text(["Copy resume command"])
                    button.dblclick()
                    if clicks == 2:
                        expect(button).to_have_text("Stop anyway?")
                        self.assertEqual(self.sent("stop"), [])
                        self.page.clock.run_for(5_000)          # it doesn't stay armed
                        expect(button).to_have_text("Stop")
                        button.press("Enter")
                        self.assertEqual(self.sent("stop"), [])
                        button.press("Enter")
                    expect(button).to_have_text("Stopping\u2026")
                    button.press("Enter")
                    self.assertEqual(self.sent("stop"), ["a"])
                    self.page.evaluate("window.ambertile.notStopped('a')")
                    expect(button).to_have_text("Stop")
                    expect(self.row("left").locator(".told")).to_have_text("Couldn\u2019t stop it.")
                    expect(self.page.locator("#say")).to_have_text("Couldn\u2019t stop it.")
                    # One that was stopped and resumed elsewhere can be stopped again.
                    button.press("Enter")
                    if clicks == 2:
                        button.press("Enter")
                    expect(button).to_have_text("Stopping\u2026")
                    self.show(ended=[session("ended", sid="a")])
                    self.show(left=[left])
                    expect(button).to_have_text("Stop")

    def test_in_the_app_a_session_can_be_pinned(self):
        for view in ("window", "panel"):
            for where, s in (("live", session("asked", sid="a", name="T", origin="iTerm")),
                             ("live", session("idle", sid="a", name="T")),
                             ("left", session("idle", sid="a", name="T", stop="x")),
                             ("ended", session("ended", sid="a", name="T"))):
                with self.subTest(view=view, where=where, state=s["state"]):
                    self.page.mouse.move(0, 0)
                    self.open_in_app(view, **{where: [s]})
                    if view == "panel" and where == "ended":
                        self.page.locator("#fold").click()
                    pin = self.page.locator(".pin")
                    expect(pin).to_have_css("opacity", "0")
                    self.page.locator(".row").hover()
                    expect(pin).to_have_css("opacity", "1")
                    expect(pin).to_have_attribute("aria-label", "Pin T")
                    pin.dblclick()
                    self.assertEqual((self.sent("pin"), self.sent("on"), self.sent("open")), (["a"], [True], []))
                    expect(pin).to_have_class("pin on")
                    self.show(**{where: [s]})                # something else changed meanwhile
                    expect(pin).to_have_class("pin on")
                    self.show(**{where: [dict(s, pinned=True)]})
                    expect(self.page.locator("#say")).to_have_text("Pinned")
                    expect(pin).to_have_attribute("aria-label", "Unpin T")
                    pin.press("Enter")
                    self.assertEqual(self.sent("on"), [True, False])
                    self.page.evaluate("window.ambertile.notPinned('a')")
                    expect(pin).to_have_class("pin on")
                    expect(self.page.locator(".told")).to_have_text("Couldn\u2019t unpin it.")
                    expect(self.page.locator("#say")).to_have_text("Couldn\u2019t unpin it.")

    def awake(self, cups):
        """As the app does when a cup changes: {sid: (full, line)}, or None without the setting."""
        self.page.evaluate("cups => window.ambertile.awake(cups)", None if cups is None else {
            sid: {"full": full, "line": line} for sid, (full, line) in cups.items()})

    def test_in_the_app_a_session_can_keep_the_mac_awake(self):
        for view in ("window", "panel"):
            for where, s in (("live", session("asked", sid="a", name="T", origin="iTerm", commands=["Build"])),
                             ("live", session("waiting", sid="a", name="T", commands=["Build"])),
                             ("live", session("running", sid="a", name="T")),
                             ("live", session("idle", sid="a", name="T", origin="iTerm", commands=["Build"])),
                             ("left", session("idle", sid="a", name="T", stop="x", commands=["Build"]))):
                with self.subTest(view=view, where=where, state=s["state"]):
                    self.page.mouse.move(0, 0)
                    self.open_in_app(view, **{where: [s]})
                    cup, line = self.page.locator(".cup"), self.page.locator(".awake")
                    self.page.locator(".row").hover()
                    expect(cup).to_be_hidden()                  # the setting is off
                    self.awake({})
                    expect(cup).to_have_css("opacity", "1")
                    expect(cup).to_have_attribute("aria-pressed", "false")
                    expect(cup).to_have_attribute("aria-label", "Keep the Mac awake for T")
                    expect(cup.locator(".steam")).to_be_hidden()
                    expect(line).to_be_hidden()
                    cup.dblclick()
                    self.assertEqual((self.sent("awake"), self.sent("on"), self.sent("open")), (["a"], [True], []))
                    self.awake({"a": (False, "Will keep it awake")})
                    self.page.mouse.move(0, 0)
                    expect(cup).to_have_class("cup on")         # and stays without the pointer
                    expect(cup).to_have_css("opacity", "1")
                    expect(cup.locator(".steam")).to_be_visible()
                    expect(cup.locator(".body")).to_have_css("fill", "none")
                    expect(line).to_have_text("Will keep it awake")
                    expect(self.page.locator("#say")).to_have_text("Will keep it awake")
                    self.awake({"a": (True, "Keeping it awake")})
                    expect(cup.locator(".body")).not_to_have_css("fill", "none")
                    expect(self.page.locator("#say")).to_have_text("Will keep it awake")     # only a click is announced
                    cup.press("Enter")
                    self.assertEqual(self.sent("on"), [True, False])
                    self.awake({})
                    expect(line).to_be_hidden()
                    expect(self.page.locator("#say")).to_have_text("No longer keeping the Mac awake for it")
                    self.awake(None)
                    expect(cup).to_be_hidden()

    def test_every_session_has_a_cup_until_it_ends(self):
        states = ("waiting", "asked", "running", "idle")        # an idle one can be turned on before a prompt
        self.open_in_app("window", live=[session(s, sid=s, short=s) for s in states],
                         left=[session("idle", sid="l", stop="x")], ended=[self.ended(1, sid="e")])
        self.awake({})
        expect(self.page.locator(".held:has(> .cup:not([hidden]))")).to_have_count(5)
        expect(self.page.locator("#ended .cup")).to_be_hidden()

    def test_a_cup_takes_the_pins_place_until_the_pin_shows(self):
        self.page.emulate_media(reduced_motion="reduce")
        for view, width in (("panel", 400), ("window", 1120), ("window", 480)):
            for state in ("waiting", "asked", "running", "idle"):
                with self.subTest(view=view, width=width, state=state):
                    self.page.set_viewport_size({"width": width, "height": 800})
                    s = session(state, sid="a", name="T")
                    self.page.mouse.move(0, 0)
                    self.open_in_app(view, live=[s])
                    self.page.set_viewport_size({"width": width, "height": 800})
                    self.awake({"a": (True, "Keeping it awake")})

                    def boxes():
                        return (self.page.locator(c).bounding_box() for c in (".since", ".cup svg", ".pin svg"))
                    time, cup, pin = boxes()
                    self.assertAlmostEqual(cup["x"], pin["x"], delta=.5)
                    self.assertLessEqual(time["x"] + time["width"], cup["x"] + 1)
                    self.assertGreater(time["x"] + time["width"], cup["x"] - 12)
                    self.page.locator(".row").hover()
                    for _ in ("pointed at", "pinned, without the pointer"):
                        time, cup, pin = boxes()
                        self.assertLessEqual(cup["x"] + cup["width"], pin["x"])
                        self.assertLessEqual(time["x"] + time["width"], cup["x"] + 1)
                        self.page.mouse.move(0, 0)
                        self.show(live=[dict(s, pinned=True)])

    def test_the_wide_lists_stay_in_columns_with_cups(self):
        self.page.set_viewport_size({"width": 1120, "height": 2000})
        self.open_in_app("window", live=[
            session("idle", sid="a", short="a", name="A", commands=["Build"]), session("idle", sid="b", short="b", name="B")],
            ended=[self.ended(1, pinned=True, resume="claude"), self.ended(2, resume="claude", prompt="A long prompt " * 9)])
        self.page.wait_for_function("matchMedia('(min-width: 961px)').matches")
        boxes = """() => Array.from(document.querySelectorAll("#pinned *, #ended *"), e => {
            const b = e.getBoundingClientRect(); return [b.x, b.width, b.height].join(); })"""
        before = self.page.evaluate(boxes)
        for cups in ({}, {"a": (True, "Keeping it awake")}):
            self.awake(cups)
            self.assertEqual(self.page.evaluate(boxes), before)
            self.assertEqual(len(set(self.page.locator("#idle .where").evaluate_all(
                "all => all.map(e => e.getBoundingClientRect().x)"))), 1)

    def test_in_a_browser_there_is_no_cup(self):
        self.open(live=[session("idle", commands=["Build"])])
        expect(self.page.locator(".cup, .awake")).to_have_count(0)

    def test_pointing_at_a_session_with_a_cup_moves_only_its_time(self):
        boxes = """() => Array.from(document.querySelectorAll("main *:not(.end, .end *, .head > .since, .head > .since *)"), e => {
            const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].join(); })"""
        for view, width in (("panel", 400), ("window", 1120), ("window", 480)):
            self.page.set_viewport_size({"width": width, "height": 2000})
            self.open_in_app(view, live=[
                session(state, "a-repo-with-a-name", sid=state, short=state, origin="Android Studio", commands=["Build"],
                        name="A title that nearly fills the line it is on", branch="a-branch-with-quite-a-long-name")
                for state in ("waiting", "asked", "running", "idle")])
            self.page.set_viewport_size({"width": width, "height": 2000})
            self.page.emulate_media(reduced_motion="reduce")
            self.awake({})
            before = self.page.evaluate(boxes)
            for held in self.page.locator(".held").all():
                with self.subTest(view=view, width=width, card=held.get_attribute("data-id")):
                    held.hover()
                    self.assertEqual(self.page.evaluate(boxes), before)
                    title, time, cup, pin = (held.locator(c).first.bounding_box()
                                             for c in (".name", ".since", ".cup svg", ".pin svg"))
                    self.assertGreaterEqual(time["x"] + 1, title["x"] + title["width"])
                    self.assertGreaterEqual(cup["x"], time["x"] + time["width"] - 1)
                    self.assertGreaterEqual(pin["x"], cup["x"] + cup["width"])
                    self.assertAlmostEqual(cup["y"], pin["y"], delta=.5)
                    place = held.locator(".repo").bounding_box()
                    if abs(place["y"] - time["y"]) < 10:         # beside it, in the wide list
                        self.assertGreaterEqual(time["x"], max(held.locator(".where span:not(.sr-only)").evaluate_all(
                            "all => all.map(e => e.getBoundingClientRect().right)")))

    def test_a_pinned_session_stays_out_of_the_ended_ones(self):
        ended = [self.ended(h) for h in range(1, 12)]
        ended[10]["pinned"] = True
        self.open_in_app("panel", ended=ended)
        expect(self.page.locator("#ended")).to_be_hidden()
        expect(self.row("pinned")).to_be_visible()
        expect(self.page.locator("#n-ended")).to_have_text("10")
        pin = self.page.locator("#pinned .pin")
        expect(pin).to_have_css("opacity", "1")
        self.page.emulate_media(reduced_motion="reduce")
        time, mark = (self.page.locator("#pinned .held").locator(c).bounding_box() for c in (".since", ".pin svg"))
        self.assertLessEqual(time["x"] + time["width"], mark["x"])      # aside for good, as its pin always shows
        pin.focus()
        self.show(ended=[dict(ended[10], prompt="it is drawn again")])
        expect(self.page.locator("#pinned .pin")).to_be_focused()

    def test_in_a_browser_a_pin_only_shows(self):
        self.open(live=[session("asked", pinned=True)],
                  ended=[self.ended(1, pinned=True)] + [self.ended(h) for h in range(2, 12)])
        expect(self.row("needs").locator(".due .pin-mark")).to_be_visible()
        expect(self.page.locator(".pin")).to_have_count(0)
        expect(self.row("pinned")).to_have_count(1)
        expect(self.row("pinned").locator(".since")).to_have_text(re.compile("^Ended .*m, pinned$"))
        expect(self.row("ended")).to_have_count(8)

    def test_a_pinned_session_says_how_long_it_can_be_resumed(self):
        for left, text in ((5 * 86400, "in 5 days"), (86400, "in 1 day"), (3600, "within a day"), (-9, "within a day")):
            self.open_in_app("panel", ended=[session("ended", pinned=True, cleanupTs=NOW + left)])
            expect(self.page.locator(".expiry")).to_have_text("Claude deletes this %s unless you resume it" % text)

    def test_in_a_browser_a_session_can_only_be_stopped_by_a_command(self):
        self.open(left=[session("idle", stop="kill -9 1")])
        expect(self.row("left").locator("button")).to_have_text(["Copy stop command"])

    def test_in_the_app_a_session_keeps_the_focus_when_its_card_changes(self):
        self.open_in_app(live=[session("idle", sid="a", origin="iTerm")])
        self.page.locator("button.row").focus()
        self.show(live=[session("waiting", sid="a", origin="iTerm")])
        expect(self.page.locator("#needs button.row")).to_be_focused()

    def test_the_panel_asks_for_the_height_it_needs(self):
        self.open_in_app("panel", live=[session("idle")])
        self.show(live=[session("idle", "repo-%d" % i, short=str(i)) for i in range(30)])
        low, high = self.sent("height")
        self.assertLess(low, 200)
        self.assertGreater(high, 1000)
        self.page.set_viewport_size({"width": 400, "height": high})
        main = self.page.locator("main")
        self.assertEqual(main.evaluate("e => e.scrollHeight"), main.evaluate("e => e.clientHeight"))

    def test_the_panel_folds_the_ended_sessions(self):
        self.open_in_app("panel", ended=[self.ended(h) for h in range(1, 12)])
        expect(self.page.locator("#ended")).to_be_hidden()
        self.page.locator("#fold").click()
        expect(self.row("ended")).to_have_count(11)
        expect(self.page.locator("#fold")).to_have_attribute("aria-expanded", "true")
        self.page.locator("#fold").click()
        expect(self.page.locator("#ended")).to_be_hidden()
        # The filter opens it, or what it found would stay hidden.
        self.page.keyboard.press("/")
        self.page.keyboard.type("repo-11")
        expect(self.page.locator("#ended .row:visible")).to_have_count(1)
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#filter")).to_be_hidden()
        expect(self.page.locator("#ended")).to_be_hidden()
        self.assertEqual(self.sent("close"), [])
        self.page.keyboard.press("Escape")
        self.assertEqual(self.sent("close"), [True])

    def test_the_panel_stays_in_place_when_the_ended_ones_fold(self):
        self.open_in_app("panel", live=[session("idle", name="Short")],
                         ended=[self.ended(1, prompt="A prompt that is long enough to fill the whole width of the panel " * 2)])
        place = "() => [document.querySelector('main').getBoundingClientRect().width, document.querySelector('#idle-section h2').getBoundingClientRect().x]"
        folded = self.page.evaluate(place)
        self.assertEqual(folded[0], 400)
        self.page.locator("#fold").click()
        self.assertEqual(self.page.evaluate(place), folded)

    def test_the_panels_buttons_ask_the_app(self):
        self.open_in_app("panel")
        self.page.get_by_role("button", name="Open in a window").click()
        self.page.get_by_role("button", name="Settings").click()
        self.assertEqual((self.sent("window"), self.sent("settings")), ([True], [True]))

    def test_how_long_ended_sessions_are_kept_is_in_hours_or_whole_days(self):
        self.open_in_app(ended=[session("ended")])
        for hours, text in ((1, "1 hour"), (24, "24 hours"), (36, "36 hours"), (72, "3 days"), (720, "30 days")):
            self.show(ended=[session("ended")], kept=hours)
            expect(self.page.locator("#kept")).to_have_text("You can resume these for %s." % text)

    def test_the_panels_filter_says_whether_it_is_open(self):
        self.open_in_app("panel", live=[session("idle")])
        button = self.page.locator("#find-button")
        expect(button).to_have_attribute("aria-expanded", "false")
        self.page.evaluate("window.ambertile.find()")       # the app's Cmd-F
        expect(button).to_have_attribute("aria-expanded", "true")
        expect(self.page.locator("#filter")).to_be_focused()
        self.page.keyboard.press("Escape")
        expect(button).to_have_attribute("aria-expanded", "false")

    def test_the_panel_says_on_one_line_that_the_terminal_was_closed(self):
        self.open_in_app("panel", left=[session("idle", stop="x")])
        title, about = (self.page.locator(q).bounding_box() for q in ("#left-section h2", "#left-about"))
        self.assertLess(title["height"], 1.5 * about["height"])

    def test_headings_skip_no_level(self):
        self.open(live=[session("waiting"), session("idle")])
        levels = self.page.locator("h1:visible, h2:visible, h3:visible").evaluate_all(
            "all => all.map(h => +h.tagName[1])")
        self.assertEqual(levels, [1, 2, 3, 2, 3])
        self.open(live=[session("idle")])
        expect(self.page.locator("#needs-title")).to_be_hidden()

    def test_the_panel_has_a_line_only_for_a_problem(self):
        self.open_in_app("panel", live=[session("idle")])
        line = self.page.locator("#updated")
        expect(line).to_be_hidden()
        self.page.evaluate("d => window.ambertile.show(d, 'Can\\'t read it.')", self.page.evaluate(
            "({page: 'v1', builtAt: 1, live: [], left: [], ended: []})"))
        expect(line).to_have_text("Can't read it.")
        # Drawing it again for another reason keeps the line.
        self.page.keyboard.press("/")
        expect(line).to_be_visible()
        self.show(live=[session("idle")])
        expect(line).to_be_hidden()

    LIMITS = [{"id": "five_hour", "title": "5-Hour", "number": "92", "percentage": 92.4, "high": True, "reset": False,
               "resets": "Resets 05:30", "runsOut": "Runs out ~04:10"},
              {"id": "seven_day", "title": "7-Day", "number": "60", "percentage": 60, "high": False, "reset": False,
               "resets": "Resets <b>Dec 24", "runsOut": ""}]

    def pass_limits(self, limits):
        self.page.evaluate("l => window.ambertile.usage(l)", limits)

    def test_the_limits_open_under_the_headline(self):
        for view in ("panel", "window"):
            with self.subTest(view):
                self.open_in_app(view, live=[session("waiting", ask="Run it")])
                button, area = self.page.locator("#usage-button"), self.page.locator("#usage")
                expect(button).to_be_hidden()                   # the user doesn't want them
                self.pass_limits(self.LIMITS)
                expect(button).to_have_attribute("aria-label", "Claude usage: 5-Hour 92%, 7-Day 60%")
                expect(area).to_be_hidden()
                card = self.page.locator("#needs .row").bounding_box()["y"]
                button.click()
                expect(button).to_have_attribute("aria-expanded", "true")
                expect(area).to_contain_text("Runs out ~04:10")
                expect(area).to_contain_text("Resets <b>Dec 24")    # text, never markup
                box = area.bounding_box()
                self.assertGreater(self.page.locator("#needs .row").bounding_box()["y"], card + 100)
                self.assertGreaterEqual(self.page.locator("#needs .row").bounding_box()["y"], box["y"] + box["height"])
                self.pass_limits(self.LIMITS[1:])               # new numbers leave it open
                expect(area).to_be_visible()
                button.click()
                expect(area).to_be_hidden()
                button.click()
                self.pass_limits([])
                expect(area).to_be_hidden()
                expect(button).to_be_hidden()

    def test_a_limit_is_red_only_when_almost_reached(self):
        self.open_in_app("panel", live=[session("idle")])
        self.page.emulate_media(color_scheme="light")
        self.pass_limits(self.LIMITS)
        colours = self.page.evaluate("""[...document.querySelectorAll('#usage-button circle:not(.track)')]
            .map(c => getComputedStyle(c).stroke)""")
        self.assertEqual(colours, ["rgb(224, 40, 30)", "rgb(130, 87, 207)"])

    def test_a_limits_ring_has_a_part_for_each_hour_or_day(self):
        self.open_in_app("panel", live=[session("idle")])
        for percentage, filled in ((0, []), (1, [.05]), (40, [1, 1]), (50, [1, 1, .5]), (100, [1] * 5)):
            with self.subTest(percentage):
                self.pass_limits([dict(self.LIMITS[0], percentage=percentage, number=str(percentage))])
                track, *used = self.page.evaluate("""[...document.querySelectorAll('#usage-button circle')]
                    .map(c => c.getAttribute("stroke-dasharray").split(" ").map(Number))""")
                part, gap = track
                self.assertAlmostEqual(part + gap, 1)
                dashes = used[0][::2] if used else []
                self.assertEqual(len(dashes), len(filled))
                for dash, share in zip(dashes, filled):
                    self.assertAlmostEqual(dash, part * share)
        self.pass_limits(self.LIMITS)
        self.assertEqual(self.page.evaluate("""[...document.querySelectorAll('#usage-button .track')]
            .map(c => c.getAttribute("pathLength"))"""), ["5", "7"])

    def test_the_usage_credits_are_a_third_ring_in_one_piece(self):
        credits = {"id": "usage_credits", "title": "Usage credits", "number": "40", "percentage": 40, "high": False,
                   "reset": False, "resets": "€4.00 of €10.00 used, as of 15:58", "runsOut": ""}
        for view in ("panel", "window"):
            with self.subTest(view):
                self.open_in_app(view, live=[session("idle")])
                self.assertIs(self.page.evaluate("window.ambertile.credits"), True)    # the app looks for it
                button = self.page.locator("#usage-button")
                self.pass_limits(self.LIMITS)
                two = button.bounding_box()["width"]
                self.pass_limits([credits] + self.LIMITS)
                self.assertAlmostEqual(button.bounding_box()["width"], two + 22)
                expect(button).to_have_attribute("aria-label", "Claude usage: Usage credits 40%, 5-Hour 92%, 7-Day 60%")
                button.click()
                expect(self.page.locator("#limits > div").first).to_contain_text("€4.00 of €10.00 used")
                for rings in ("#usage-button", "#usage"):
                    self.assertEqual(self.page.evaluate("""q => [...document.querySelectorAll(q + ' circle')].slice(0, 2)
                        .map(c => c.getAttribute("stroke-dasharray"))""", rings), ["1 0", "0.4 1"])
                radii = self.page.evaluate("""[...document.querySelectorAll('#usage .track')]
                    .map(c => +c.getAttribute("r"))""")
                self.assertEqual(radii, [43.5, 34.5, 25.5])

    def test_the_history_opens_from_the_limits(self):
        for view in ("panel", "window"):
            with self.subTest(view):
                self.open_in_app(view, live=[session("idle")])
                self.pass_limits(self.LIMITS)
                self.page.locator("#usage-button").click()
                expect(self.page.locator("#usage .more")).to_have_count(0)      # an older app, or no full week yet
                limits = [self.LIMITS[0], dict(self.LIMITS[1], history=True)]
                self.pass_limits(limits)
                button = self.page.get_by_role("button", name="History…")
                box, line = button.bounding_box(), self.page.locator("#limits p").last.bounding_box()
                self.assertGreaterEqual(box["y"], line["y"] + line["height"])   # under it, and as high as a line
                self.assertLessEqual(box["height"], 16)
                button.click()
                self.assertEqual(self.sent("history"), [True])
                button.focus()
                self.pass_limits(limits)
                expect(button).to_be_focused()                                  # new numbers draw it again

    def test_the_panel_tells_its_height_when_the_limits_open(self):
        self.open_in_app("panel", live=[session("idle")])
        self.pass_limits(self.LIMITS)
        before = self.sent("height")[-1]
        self.page.locator("#usage-button").click()
        self.assertGreater(self.sent("height")[-1], before + 100)

    def test_the_windows_filter_is_in_its_toolbar(self):
        self.open_in_app(live=[session("idle", "web"), session("idle", "api")])
        expect(self.page.locator("#filter")).to_be_hidden()
        self.page.keyboard.press("/")
        self.assertEqual(self.sent("find"), [True])
        self.page.evaluate("window.ambertile.filter('web')")
        expect(self.row("idle")).to_have_count(1)

    def test_buttons_copy_their_command(self):
        self.page.add_init_script("""Object.defineProperty(navigator, "clipboard", {value: {
            writeText: t => { window.copied = t; return window.refuse ? Promise.reject()
                                                                      : Promise.resolve(); }}});""")
        self.open(ended=[session("ended", resume="cd /a && claude --resume x")],
                  left=[session("idle", stop="kill -9 1", resume="kill -9 1; claude")])
        for button, command in ((self.row("ended").locator("button"), "cd /a && claude --resume x"),
                                (self.row("left").locator("button").nth(0), "kill -9 1; claude"),
                                (self.row("left").locator("button").nth(1), "kill -9 1")):
            with self.subTest(command=command):
                label = button.text_content()
                self.page.evaluate("window.refuse = true")
                button.click()
                expect(button).to_have_text("Couldn't copy")
                self.page.evaluate("window.refuse = false")
                button.click()
                expect(button).to_have_text("Copied")
                self.assertEqual(self.page.evaluate("window.copied"), command)
                self.page.clock.run_for(1_500)
                expect(button).to_have_text(label)

    def test_hidden_tab_still_shows_that_a_session_needs_the_user(self):
        self.page.add_init_script("""Object.defineProperty(document, "visibilityState",
                                                             {value: "hidden"});""")
        self.open(live=[session("running")])
        self.write(live=[session("waiting")])
        self.page.clock.run_for(10_000)
        expect(self.page).to_have_title("(1) Ambertile")

    def test_unreadable_data_is_reported(self):
        self.open(live=[session("running")])
        (self.folder / "sessions.js").unlink()
        self.page.clock.run_for(10_000)
        expect(self.page.locator("#updated")).to_contain_text("Can't read the data. Showing")
        expect(self.row()).to_have_count(1)
        self.page.locator("#filter").fill("repo")           # drawn again for another reason
        expect(self.page.locator("#updated")).to_contain_text("Can't read the data. Showing")
        self.write(live=[session("running")])
        self.page.clock.run_for(10_000)
        expect(self.page.locator("#updated")).to_contain_text("Last change")
        (self.folder / "sessions.js").unlink()
        self.page.reload()
        expect(self.page.locator("h1")).to_have_text("Can't read sessions.js")

    def test_the_last_change_says_the_day_unless_it_is_today(self):
        self.open(live=[session("idle")])
        self.page.clock.fast_forward(3 * 86_400_000)
        expect(self.page.locator("#updated")).to_have_text(re.compile(r"^Last change .*\d.*, \d\d:\d\d$"))

    def test_nothing_overflows_a_narrow_window(self):
        self.page.set_viewport_size({"width": 360, "height": 800})
        long = "a-very-long-word-without-any-spaces-" * 5
        texts = dict(name=long, branch=long, worktree=long, prompt=long, agents=[long],
                     ask=long, step=long, origin=long)
        self.open(live=[session(s, long, **texts) for s in ("waiting", "running", "idle")],
                  left=[session("idle", long, stop="x", resume="x", **texts)],
                  ended=[session("ended", long, resume="x", **texts)])
        for width in (360, 700, 961, 1280):
            with self.subTest(width=width):
                self.resize(width)
                self.assertLessEqual(
                    self.page.evaluate("document.documentElement.scrollWidth"), width)

    def test_running_comes_right_after_what_needs_the_user_in_a_narrow_window(self):
        self.page.set_viewport_size({"width": 400, "height": 800})
        self.open(live=[session(s) for s in ("waiting", "running", "idle")],
                  left=[session("idle", stop="x")], ended=[session("ended")])
        tops = [self.row(s).bounding_box()["y"] for s in ("needs", "running", "idle", "left", "ended")]
        self.assertEqual(tops, sorted(tops))

    def test_cards_look_the_same_in_one_column_and_two(self):
        self.open(live=[session("running"), session("running", "z")],
                  left=[session("idle", stop="x"), session("idle", "z", stop="x")])
        looks = []
        for width in (1280, 400):
            self.resize(width)
            looks.append(self.page.evaluate("""[...document.querySelectorAll(".row, .about")].map(r => {
                const s = getComputedStyle(r);
                return [s.padding, s.borderTopWidth, s.display]; }).sort()"""))
        self.assertEqual(*looks)

    def test_tab_key_follows_the_screen_at_any_width(self):
        self.open(live=[session("idle")], left=[session("idle", stop="left")],
                  ended=[session("ended", resume="ended")])
        for width, order in ((400, ["left", "ended"]), (1280, ["ended", "left"]),
                             (400, ["left", "ended"])):
            with self.subTest(width=width):
                self.resize(width)
                self.page.locator("#filter").focus()
                reached = []
                for _ in order:
                    # As in Safari, only this one stops at buttons.
                    self.page.keyboard.press("Alt+Tab" if WEBKIT else "Tab")
                    reached.append(self.page.evaluate("document.activeElement.dataset.cmd"))
                self.assertEqual(reached, order)

    def test_new_data_appears_after_two_seconds(self):
        self.open(live=[session("running")])
        self.write(live=[session("waiting")])
        self.page.clock.run_for(1_000)
        time.sleep(0.2)
        expect(self.row("running")).to_have_count(1)
        self.page.clock.run_for(1_000)
        expect(self.row("needs")).to_have_count(1)

    def test_hidden_tab_refreshes_every_ten_seconds(self):
        self.page.add_init_script("""Object.defineProperty(document, "visibilityState",
                                                             {value: "hidden"});""")
        self.open(live=[session("running")])
        self.write(live=[session("waiting")])
        self.page.clock.run_for(7_000)
        time.sleep(0.2)
        expect(self.page).to_have_title("Ambertile")
        self.page.clock.run_for(3_000)
        expect(self.page).to_have_title("(1) Ambertile")

    def test_no_time_counts_seconds(self):
        ages = (0, 59, 60, 89, 90, 5399, 5400)
        self.open(ended=[session("ended", short=str(a), endedTs=NOW - a) for a in ages])
        self.assertEqual(self.row("ended").locator(".time").all_text_contents(),
                         ["<1m", "<1m", "1m", "1m", "2m", "90m", "2h"])
        expect(self.page.locator("#updated")).to_have_text(re.compile(r"^Last change \d\d:\d\d$"))

    def test_working_session_updates_its_time_without_a_redraw(self):
        for section in ("live", "left"):
            with self.subTest(section=section):
                self.open(**{section: [session("running", ts=NOW - 50, turnTs=NOW - 300, step="One"),
                                       session("running", "z", short="2")]})
                self.page.evaluate("document.querySelectorAll('.row').forEach(r => r.dataset.old = 1)")
                first = self.page.locator(".since").first.text_content()
                self.write(**{section: [session("running", ts=NOW, turnTs=NOW, step="Two"),
                                        session("running", "z", short="2")]})
                self.page.clock.run_for(2_000)
                expect(self.page.locator(".since").first).not_to_have_text(first)
                expect(self.page.locator(".since").first).to_have_text(re.compile(r" <1m$"))
                if section == "live":
                    expect(self.page.locator(".step").first).to_have_text("Two")
                expect(self.page.locator("[data-old]")).to_have_count(2)

    def test_loads_nothing_but_its_own_files(self):
        requests = []
        self.page.on("request", lambda r: requests.append(r.url))
        self.open(live=[session("waiting")])
        self.page.clock.run_for(10_000)
        loaded = {u.split("?")[0] for u in requests if not u.startswith("data:")}
        self.assertEqual(loaded, {(self.folder / f).as_uri() for f in ("index.html", "sessions.js")})

    def test_the_theme_follows_the_system_at_once(self):
        background = "getComputedStyle(document.body).backgroundColor"
        for view in ("", "panel", "window"):
            with self.subTest(view=view):
                self.page.emulate_media(color_scheme="light")
                self.open_in_app(view) if view else self.open()
                light = self.page.evaluate(background)
                self.page.emulate_media(color_scheme="dark")
                dark = self.page.evaluate(background)
                self.assertNotEqual(dark, light)
                # Unless the user chose one.
                for chosen, colour in (("light", light), ("dark", dark), ("system", dark)):
                    if view:
                        self.show(theme=chosen)
                    else:
                        self.write(theme=chosen)
                        self.page.clock.run_for(2_000)
                    self.page.wait_for_function("c => %s === c" % background, arg=colour)

    def test_a_chosen_theme_is_there_before_the_page_is_drawn(self):
        self.write(theme="dark")
        context = self.browser.new_context()         # without the fake clock, which has its own frames
        self.addCleanup(context.close)
        page = context.new_page()
        page.add_init_script("""requestAnimationFrame(function () {
            window.first = document.documentElement.style.colorScheme || "none"; });""")
        page.goto((self.folder / "index.html").as_uri())
        page.wait_for_function("window.first")
        self.assertEqual(page.evaluate("window.first"), "dark")


if __name__ == "__main__":
    unittest.main()
