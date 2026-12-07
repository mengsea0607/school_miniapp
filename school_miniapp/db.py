"""SQLite storage for the school Mini App (stdlib only, synchronous).

Model: every class studies a morning session (periods 1-4, 7-11) and an afternoon
session (periods 5-8, 1-5pm) according to the timetable; Saturday has periods 1-4
only. Attendance is recorded per class x date x session.
"""
import datetime as dt
import secrets
import sqlite3
from contextlib import contextmanager

import import_excel as ie

STATUSES = ["P", "A", "L", "E"]          # present, absent, late, excused
ICON = {"P": "✅", "A": "❌", "L": "🕒", "E": "📝"}
LABEL = {"P": "មកដល់", "A": "អវត្តមាន", "L": "មកយឺត", "E": "សុំច្បាប់"}
SESSIONS = {"am": "🌅 ព្រឹក ៧-១១", "pm": "🌇 រសៀល ១-៥"}
PERIODS = {"am": (1, 2, 3, 4), "pm": (5, 6, 7, 8)}
SESSION_OF_PERIOD = {p: s for s, ps in PERIODS.items() for p in ps}
WEEKDAYS = {1: "ចន្ទ", 2: "អង្គារ", 3: "ពុធ", 4: "ព្រហស្បតិ៍", 5: "សុក្រ", 6: "សៅរ៍"}

DEFAULT_EXAMS = [
    ("ប្រចាំខែ ១", 100), ("ប្រចាំខែ ២", 100), ("ឆមាសទី១", 100),
    ("ប្រចាំខែ ៣", 100), ("ប្រចាំខែ ៤", 100), ("ឆមាសទី២", 100),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS teachers(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, role TEXT DEFAULT '',
  homeroom TEXT, tg_id INTEGER UNIQUE, link_code TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS teacher_codes(
  code TEXT PRIMARY KEY, teacher_id INTEGER NOT NULL REFERENCES teachers(id));
CREATE TABLE IF NOT EXISTS classes(
  name TEXT PRIMARY KEY, grade INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS assignments(
  id INTEGER PRIMARY KEY, teacher_id INTEGER NOT NULL REFERENCES teachers(id),
  code TEXT, subject TEXT NOT NULL, class_name TEXT NOT NULL, hours TEXT);
CREATE TABLE IF NOT EXISTS schedule(
  class_name TEXT NOT NULL, weekday INTEGER NOT NULL, period INTEGER NOT NULL,
  code TEXT NOT NULL, teacher_id INTEGER, subject TEXT,
  PRIMARY KEY(class_name, weekday, period));
CREATE TABLE IF NOT EXISTS students(
  id INTEGER PRIMARY KEY, class_name TEXT NOT NULL, no INTEGER, name TEXT NOT NULL,
  sex TEXT, code TEXT, dob TEXT, UNIQUE(class_name, name));
CREATE TABLE IF NOT EXISTS student_att(
  date TEXT NOT NULL, session TEXT NOT NULL, class_name TEXT NOT NULL,
  student_id INTEGER NOT NULL, status TEXT NOT NULL, marked_by INTEGER, updated_at TEXT,
  PRIMARY KEY(date, session, student_id));
CREATE TABLE IF NOT EXISTS att_sessions(
  date TEXT NOT NULL, session TEXT NOT NULL, class_name TEXT NOT NULL,
  taken_by INTEGER, taken_at TEXT, PRIMARY KEY(date, session, class_name));
CREATE TABLE IF NOT EXISTS teacher_att(
  date TEXT NOT NULL, session TEXT NOT NULL, teacher_id INTEGER NOT NULL,
  status TEXT NOT NULL, marked_by INTEGER, updated_at TEXT,
  PRIMARY KEY(date, session, teacher_id));
CREATE TABLE IF NOT EXISTS teacher_sessions(
  date TEXT NOT NULL, session TEXT NOT NULL, taken_by INTEGER, taken_at TEXT,
  PRIMARY KEY(date, session));
CREATE TABLE IF NOT EXISTS exams(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, max_score REAL NOT NULL DEFAULT 100);
CREATE TABLE IF NOT EXISTS scores(
  student_id INTEGER NOT NULL, subject TEXT NOT NULL, exam_id INTEGER NOT NULL,
  score REAL NOT NULL, entered_by INTEGER, updated_at TEXT,
  PRIMARY KEY(student_id, subject, exam_id));
"""


def now_iso():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).isoformat(timespec="seconds")


class DB:
    def __init__(self, path):
        self.path = path
        with self.conn() as c:
            c.executescript(SCHEMA)
            if not c.execute("SELECT 1 FROM exams").fetchone():
                c.executemany("INSERT INTO exams(name,max_score) VALUES(?,?)", DEFAULT_EXAMS)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def q(self, sql, args=()):
        with self.conn() as c:
            return c.execute(sql, args).fetchall()

    def q1(self, sql, args=()):
        r = self.q(sql, args)
        return r[0] if r else None

    # ------------------------------------------------------------ seeding
    def seed_from_excel(self, parsed):
        """Idempotent: keeps tg links / link codes / students / attendance."""
        with self.conn() as c:
            for cls in parsed["classes"]:
                c.execute("INSERT OR IGNORE INTO classes(name,grade) VALUES(?,?)",
                          (cls, ie.class_grade(cls)))
            c.execute("DELETE FROM assignments")
            c.execute("DELETE FROM teacher_codes")
            for t in parsed["teachers"]:
                c.execute(
                    "INSERT INTO teachers(name,role,homeroom) VALUES(?,?,?) "
                    "ON CONFLICT(name) DO UPDATE SET role=excluded.role, homeroom=excluded.homeroom",
                    (t["name"], t["role"], t["homeroom"]))
                row = c.execute("SELECT id, link_code FROM teachers WHERE name=?",
                                (t["name"],)).fetchone()
                if not row["link_code"]:
                    c.execute("UPDATE teachers SET link_code=? WHERE id=?",
                              (self._new_code(c), row["id"]))
                for code in t.get("codes", ()):
                    c.execute("INSERT OR REPLACE INTO teacher_codes VALUES(?,?)", (code, row["id"]))
                for a in t["assignments"]:
                    c.execute(
                        "INSERT INTO assignments(teacher_id,code,subject,class_name,hours) "
                        "VALUES(?,?,?,?,?)",
                        (row["id"], ie.norm_code(a["code"]), a["subject"], a["class"], a["hours"]))

    def seed_schedule(self, entries):
        """entries: [(class, weekday, period, code)]. Resolves code -> teacher.
        Teaching pairs found only in the timetable are added to `assignments` so the
        teacher can enter scores for them. Returns {'unresolved': [...], 'extra': [...]}"""
        unresolved, extra = [], []
        with self.conn() as c:
            codes = {r["code"]: r["teacher_id"] for r in c.execute("SELECT * FROM teacher_codes")}
            known = {(r["teacher_id"], r["code"], r["class_name"])
                     for r in c.execute("SELECT * FROM assignments")}
            c.execute("DELETE FROM schedule")
            added = set()
            for cls, wd, per, code in entries:
                tid = codes.get(code)
                subj = ie.subject_name(code)
                c.execute("INSERT OR REPLACE INTO schedule VALUES(?,?,?,?,?,?)",
                          (cls, wd, per, code, tid, subj))
                if tid is None:
                    unresolved.append((cls, wd, per, code))
                elif (tid, code, cls) not in known and (tid, code, cls) not in added:
                    added.add((tid, code, cls))
                    extra.append((cls, code))
                    c.execute("INSERT INTO assignments(teacher_id,code,subject,class_name,hours) "
                              "VALUES(?,?,?,?,?)", (tid, code, subj, cls, "កាលវិភាគ"))
        return {"unresolved": unresolved, "extra": extra}

    @staticmethod
    def _new_code(c):
        while True:
            code = f"{secrets.randbelow(900000) + 100000}"
            if not c.execute("SELECT 1 FROM teachers WHERE link_code=?", (code,)).fetchone():
                return code

    def has_teachers(self):
        return bool(self.q1("SELECT 1 FROM teachers"))

    def has_schedule(self):
        return bool(self.q1("SELECT 1 FROM schedule"))

    # ------------------------------------------------------------ teachers
    def teacher_by_tg(self, tg_id):
        return self.q1("SELECT * FROM teachers WHERE tg_id=?", (tg_id,))

    def teacher(self, tid):
        return self.q1("SELECT * FROM teachers WHERE id=?", (tid,))

    def link_teacher(self, code, tg_id):
        """Returns (teacher_row|None, error|None)."""
        t = self.q1("SELECT * FROM teachers WHERE link_code=?", (code.strip(),))
        if not t:
            return None, "not_found"
        if t["tg_id"] and t["tg_id"] != tg_id:
            return None, "taken"
        with self.conn() as c:
            c.execute("UPDATE teachers SET tg_id=NULL WHERE tg_id=? AND id!=?", (tg_id, t["id"]))
            c.execute("UPDATE teachers SET tg_id=? WHERE id=?", (tg_id, t["id"]))
        return self.teacher(t["id"]), None

    def unlink_teacher(self, tid):
        with self.conn() as c:
            c.execute("UPDATE teachers SET tg_id=NULL, link_code=? WHERE id=?",
                      (self._new_code(c), tid))

    def all_teachers(self):
        return self.q("SELECT * FROM teachers ORDER BY id")

    # ------------------------------------------------------------- classes
    def classes(self):
        rows = self.q("SELECT * FROM classes")
        return sorted(rows, key=lambda r: ie.class_sort_key(r["name"]))

    def teacher_classes(self, tid):
        """Classes a teacher teaches or heads (homeroom first)."""
        t = self.teacher(tid)
        names = {r["class_name"] for r in
                 self.q("SELECT DISTINCT class_name FROM assignments WHERE teacher_id=?", (tid,))}
        names |= {r["class_name"] for r in
                  self.q("SELECT DISTINCT class_name FROM schedule WHERE teacher_id=?", (tid,))}
        if t and t["homeroom"]:
            names.add(t["homeroom"])
        home = t["homeroom"] if t else None
        return sorted(names, key=lambda n: (n != home, ie.class_sort_key(n)))

    def teacher_assignments(self, tid):
        rows = self.q("SELECT * FROM assignments WHERE teacher_id=?", (tid,))
        return sorted(rows, key=lambda r: (r["subject"], ie.class_sort_key(r["class_name"])))

    def assignment(self, aid):
        return self.q1("SELECT * FROM assignments WHERE id=?", (aid,))

    def can_mark_class(self, tid, cls):
        return cls in self.teacher_classes(tid)

    # ------------------------------------------------------------ timetable
    def class_sessions(self, cls, weekday):
        """Sessions ('am'/'pm') in which the class has lessons on this weekday."""
        rows = self.q("SELECT period FROM schedule WHERE class_name=? AND weekday=?", (cls, weekday))
        return [s for s in ("am", "pm") if any(SESSION_OF_PERIOD.get(r["period"]) == s for r in rows)]

    def class_timetable(self, cls):
        """{weekday: {period: {subject, code, teacher, unresolved}}}"""
        out = {}
        for r in self.q("SELECT s.*, t.name AS tname FROM schedule s "
                        "LEFT JOIN teachers t ON t.id=s.teacher_id WHERE class_name=?", (cls,)):
            out.setdefault(r["weekday"], {})[r["period"]] = {
                "subject": r["subject"], "code": r["code"], "teacher": r["tname"],
                "unresolved": r["teacher_id"] is None}
        return out

    def teacher_timetable(self, tid):
        """{weekday: {period: [{class, subject}]}}"""
        out = {}
        for r in self.q("SELECT class_name, weekday, period, subject FROM schedule WHERE teacher_id=?",
                        (tid,)):
            out.setdefault(r["weekday"], {}).setdefault(r["period"], []).append(
                {"class": r["class_name"], "subject": r["subject"]})
        return out

    def teacher_day(self, tid, weekday):
        """[(period, class, subject)] sorted."""
        rows = self.q("SELECT period, class_name, subject FROM schedule "
                      "WHERE teacher_id=? AND weekday=? ORDER BY period", (tid, weekday))
        return [(r["period"], r["class_name"], r["subject"]) for r in rows]

    # ------------------------------------------------------------ students
    def students(self, cls):
        rows = self.q("SELECT * FROM students WHERE class_name=?", (cls,))
        return sorted(rows, key=lambda r: (r["no"] is None, r["no"] or 0, r["id"]))

    def student(self, sid):
        return self.q1("SELECT * FROM students WHERE id=?", (sid,))

    def student_count(self):
        return self.q1("SELECT COUNT(*) n FROM students")["n"]

    def add_students(self, rows):
        """rows: (class, no|None, name, sex|None[, code, dob]) -> (added, skipped)."""
        added = skipped = 0
        with self.conn() as c:
            for row in rows:
                cls, no, name, sex = row[:4]
                code, dob = (row[4], row[5]) if len(row) >= 6 else (None, None)
                if not c.execute("SELECT 1 FROM classes WHERE name=?", (cls,)).fetchone():
                    skipped += 1
                    continue
                if c.execute("SELECT 1 FROM students WHERE class_name=? AND name=?",
                             (cls, name)).fetchone():
                    skipped += 1
                    continue
                if no is None:
                    no = (c.execute("SELECT COALESCE(MAX(no),0) m FROM students WHERE class_name=?",
                                    (cls,)).fetchone()["m"]) + 1
                c.execute("INSERT INTO students(class_name,no,name,sex,code,dob) VALUES(?,?,?,?,?,?)",
                          (cls, no, name, sex, code, dob))
                added += 1
        return added, skipped

    # ------------------------------------------------- student attendance
    def student_status_map(self, date, session, cls):
        return {r["student_id"]: r["status"] for r in self.q(
            "SELECT student_id,status FROM student_att WHERE date=? AND session=? AND class_name=?",
            (date, session, cls))}

    def set_student_status(self, date, session, cls, sid, status, by):
        with self.conn() as c:
            c.execute(
                "INSERT INTO student_att(date,session,class_name,student_id,status,marked_by,updated_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(date,session,student_id) DO UPDATE SET "
                "status=excluded.status, marked_by=excluded.marked_by, updated_at=excluded.updated_at",
                (date, session, cls, sid, status, by, now_iso()))

    def finish_student_att(self, date, session, cls, by):
        """Unmarked students become present; the session is recorded as taken."""
        have = self.student_status_map(date, session, cls)
        for s in self.students(cls):
            if s["id"] not in have:
                self.set_student_status(date, session, cls, s["id"], "P", by)
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO att_sessions VALUES(?,?,?,?,?)",
                      (date, session, cls, by, now_iso()))

    def session_taken(self, date, session, cls):
        return bool(self.q1("SELECT 1 FROM att_sessions WHERE date=? AND session=? AND class_name=?",
                            (date, session, cls)))

    def class_summary(self, date, session, cls):
        counts = {s: 0 for s in STATUSES}
        for st in self.student_status_map(date, session, cls).values():
            counts[st] += 1
        return counts

    def class_not_present(self, date, session, cls):
        m = self.student_status_map(date, session, cls)
        return [(s, m[s["id"]]) for s in self.students(cls) if m.get(s["id"], "P") != "P"]

    def month_student_report(self, ym, cls):
        """-> ([(student, {A:n,L:n,E:n})], sessions_recorded)"""
        per = {}
        for r in self.q(
                "SELECT student_id,status,COUNT(*) n FROM student_att "
                "WHERE class_name=? AND date LIKE ? GROUP BY student_id,status", (cls, ym + "%")):
            per.setdefault(r["student_id"], {})[r["status"]] = r["n"]
        days = self.q1("SELECT COUNT(*) n FROM att_sessions WHERE class_name=? AND date LIKE ?",
                       (cls, ym + "%"))["n"]
        return [(s, per.get(s["id"], {})) for s in self.students(cls)], days

    # ------------------------------------------------- teacher attendance
    def teachers_for_session(self, weekday, session, include_all=False):
        """Teachers with a lesson in this session on this weekday, plus staff who have
        no teaching code at all (director/secretary...), on Mon-Sat."""
        if weekday not in WEEKDAYS or not self.q1(
                "SELECT 1 FROM schedule WHERE weekday=? AND period IN (%s)"
                % ",".join(map(str, PERIODS[session])), (weekday,)):
            return []                       # no lessons in this session (e.g. Saturday pm)
        scheduled = {r["teacher_id"] for r in self.q(
            "SELECT DISTINCT teacher_id FROM schedule WHERE weekday=? AND teacher_id IS NOT NULL "
            "AND period IN (%s)" % ",".join(map(str, PERIODS[session])), (weekday,))}
        with_codes = {r["teacher_id"] for r in self.q("SELECT DISTINCT teacher_id FROM teacher_codes")}
        out = []
        for t in self.all_teachers():
            if include_all or t["id"] in scheduled or t["id"] not in with_codes:
                out.append(t)
        return out

    def teacher_status_map(self, date, session):
        return {r["teacher_id"]: r["status"] for r in self.q(
            "SELECT teacher_id,status FROM teacher_att WHERE date=? AND session=?", (date, session))}

    def set_teacher_status(self, date, session, tid, status, by):
        with self.conn() as c:
            c.execute(
                "INSERT INTO teacher_att(date,session,teacher_id,status,marked_by,updated_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(date,session,teacher_id) DO UPDATE SET "
                "status=excluded.status, marked_by=excluded.marked_by, updated_at=excluded.updated_at",
                (date, session, tid, status, by, now_iso()))

    def finish_teacher_att(self, date, weekday, session, by):
        have = self.teacher_status_map(date, session)
        for t in self.teachers_for_session(weekday, session):
            if t["id"] not in have:
                self.set_teacher_status(date, session, t["id"], "P", by)
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO teacher_sessions VALUES(?,?,?,?)",
                      (date, session, by, now_iso()))

    def timetable_issues(self):
        """Data problems in the Excel files, for the admin to review."""
        unresolved = [dict(r) for r in self.q(
            "SELECT class_name, weekday, period, code FROM schedule WHERE teacher_id IS NULL "
            "ORDER BY class_name, weekday, period")]
        extra = [dict(r) for r in self.q(
            "SELECT a.class_name, a.code, t.name AS teacher FROM assignments a "
            "JOIN teachers t ON t.id=a.teacher_id WHERE a.hours='កាលវិភាគ' "
            "ORDER BY a.class_name, a.code")]
        unscheduled = [dict(r) for r in self.q(
            "SELECT a.class_name, a.code, t.name AS teacher FROM assignments a "
            "JOIN teachers t ON t.id=a.teacher_id WHERE a.hours!='កាលវិភាគ' AND NOT EXISTS ("
            "SELECT 1 FROM schedule s WHERE s.class_name=a.class_name AND s.teacher_id=a.teacher_id "
            "AND s.code=a.code) ORDER BY a.class_name, a.code")]
        return {"unresolved": unresolved, "extra": extra, "unscheduled": unscheduled}

    def teacher_session_taken(self, date, session):
        return bool(self.q1("SELECT 1 FROM teacher_sessions WHERE date=? AND session=?",
                            (date, session)))

    # --------------------------------------------------------------- scores
    def exams(self):
        return self.q("SELECT * FROM exams ORDER BY id")

    def exam(self, eid):
        return self.q1("SELECT * FROM exams WHERE id=?", (eid,))

    def add_exam(self, name, max_score=100):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO exams(id,name,max_score) VALUES("
                      "(SELECT id FROM exams WHERE name=?),?,?)", (name, name, max_score))

    def set_score(self, sid, subject, eid, score, by):
        with self.conn() as c:
            c.execute(
                "INSERT INTO scores(student_id,subject,exam_id,score,entered_by,updated_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(student_id,subject,exam_id) DO UPDATE SET "
                "score=excluded.score, entered_by=excluded.entered_by, updated_at=excluded.updated_at",
                (sid, subject, eid, score, by, now_iso()))

    def score_map(self, cls, subject, eid):
        return {r["student_id"]: r["score"] for r in self.q(
            "SELECT sc.student_id, sc.score FROM scores sc JOIN students s ON s.id=sc.student_id "
            "WHERE s.class_name=? AND sc.subject=? AND sc.exam_id=?", (cls, subject, eid))}

    # ---------------------------------------------------------------- admin
    def attendance_overview(self, date, weekday):
        """Per session: classes with lessons, which are still pending, totals, teachers."""
        res = {}
        for session in SESSIONS:
            classes = [c["name"] for c in self.classes()
                       if session in self.class_sessions(c["name"], weekday)]
            pending = [c for c in classes if not self.session_taken(date, session, c)
                       and self.students(c)]
            totals = {s: 0 for s in STATUSES}
            for c in classes:
                for k, v in self.class_summary(date, session, c).items():
                    totals[k] += v
            tmap = self.teacher_status_map(date, session)
            res[session] = {
                "classes": classes, "pending": pending, "totals": totals,
                "teacher_taken": self.teacher_session_taken(date, session),
                "teacher_not_present": [(self.teacher(tid), st) for tid, st in tmap.items()
                                        if st != "P"],
            }
        return res
