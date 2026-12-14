"""Keeping practice questions about the subject, not the course paperwork.

Slides and notes are full of pages that are about the course rather than the subject: agendas, summaries that
list textbook sections, reading lists, logistics. Questions written from them test trivia ("list the textbook
sections..."), so those pages are left out of question generation and such questions are dropped.
"""
import re

from .db import page_title

_ADMIN_TITLE = re.compile(
    r"^(summary|overview|outline|agenda|today'?s? (agenda|plan|class)|plan for today|readings?|required readings?|"
    r"references|bibliography|further reading|textbook|questions\??|any questions\??|q ?& ?a|thank you|thanks|"
    r"announcements?|reminders?|logistics|administrivia|course (information|info|logistics|outline|policies)|"
    r"syllabus|grading|assessments?|evaluation|office hours|contact( information)?|acknowledge?ments|credits|"
    r"learning (objectives|outcomes)|objectives|next (week|class|lecture)|coming up|schedule)\b", re.I)
_SECTION_REF = re.compile(r"\b(sec(tion)?s?\.?|ch(apter)?s?\.?|pp?\.)\s*\d+(\.\d+)*", re.I)
_LOGISTICS = re.compile(r"\b(due date|deadline|submit|submission|midterm|final exam|quiz \d|assignment \d|"
                        r"office hours|tutorial|lab \d|marks?|grade[sd]?|weight(ing)?|%\s*of)\b", re.I)

META_QUESTION = re.compile(
    r"\b(textbook|text book|reading|readings|syllabus|lecture|slide|slides|section|sections|chapter|chapters)\b"
    r".{0,60}\b(number|numbers|title|titles|listed|lists?|covered|covers?|named|order|which (week|lecture))\b"
    r"|\b(list|name|identify|which)\b.{0,40}\b(textbook|readings?|sections|chapters|slides|lectures)\b"
    r"|\b(sec(tion)?|ch(apter)?)\.?\s*\d+\.\d+"
    r"|\b(according to|as (listed|stated|shown) (in|on)) the (slides?|lecture|summary|outline|textbook)\b"
    r"|\bwhich (week|lecture|slide)\b", re.I)


def is_admin_page(text: str) -> bool:
    title = page_title(text)
    if _ADMIN_TITLE.search(title):
        return True
    lines = [ln for ln in text.splitlines()[1:] if ln.strip()]
    if not lines:
        return False
    refs = sum(1 for ln in lines if _SECTION_REF.search(ln))
    logistics = sum(1 for ln in lines if _LOGISTICS.search(ln))
    return refs / len(lines) >= 0.3 or logistics / len(lines) >= 0.4


def is_meta_question(prompt: str) -> bool:
    return bool(META_QUESTION.search(prompt))
