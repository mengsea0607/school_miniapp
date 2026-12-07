"""Open the DB and seed teachers/classes/students from the Excel files on first run."""
import logging
import os

import import_excel as ie
from db import DB

log = logging.getLogger("bootstrap")
HERE = os.path.dirname(os.path.abspath(__file__))


def open_db(db_path, teachers_xlsx=None, students_xlsx=None, schedule_xlsx=None):
    teachers_xlsx = teachers_xlsx or os.path.join(HERE, "data", "teachers.xlsx")
    students_xlsx = students_xlsx or os.path.join(HERE, "data", "students.xlsx")
    schedule_xlsx = schedule_xlsx or os.path.join(HERE, "data", "schedule.xlsx")
    db = DB(db_path)
    if not db.has_teachers():
        parsed = ie.parse_workbook(teachers_xlsx)
        db.seed_from_excel(parsed)
        log.info("seeded %d teachers, %d classes", len(parsed["teachers"]), len(parsed["classes"]))
    if not db.has_schedule() and os.path.exists(schedule_xlsx):
        res = db.seed_schedule(ie.parse_schedule(schedule_xlsx))
        log.info("seeded timetable; %d unresolved cells, %d extra class pairs",
                 len(res["unresolved"]), len(res["extra"]))
        for cls, wd, per, code in res["unresolved"]:
            log.warning("កាលវិភាគ %s ថ្ងៃទី%d ម៉ោង%d កូដ '%s' រកមិនឃើញគ្រូ", cls, wd, per, code)
    if db.student_count() == 0 and os.path.exists(students_xlsx):
        rows, warnings = ie.read_ministry_students(students_xlsx)
        added, skipped = db.add_students(rows)
        log.info("seeded %d students (%d skipped)", added, skipped)
        for w in warnings:
            log.warning(w)
    return db
