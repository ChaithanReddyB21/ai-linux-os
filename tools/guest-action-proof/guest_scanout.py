"""Exact synthetic Qt-free fixture landmarks, not desktop or input authority."""
from dataclasses import dataclass
import re

HEADER = re.compile(rb"P6\n([0-9]{3,4}) ([0-9]{3,4})\n255\n")
BORDER = bytes.fromhex("F2F3FA")
BACKDROP = bytes.fromhex("142238")
AMBER = bytes.fromhex("FFBB61")
FOCUS = bytes.fromhex("56E3BA")
TEXT = bytes.fromhex("CEDAEE")
CARD = bytes.fromhex("29374F")
NEEDLE = AMBER * 13


@dataclass(frozen=True, slots=True)
class Reading:
    width: int
    height: int
    left: int
    top: int
    state: str


def classify(frame: bytes) -> Reading | None:
    """Accept a unique exact-mark 1× fixture without retaining the frame."""
    if type(frame) is not bytes or len(frame) > 1920 * 1080 * 3 + 32:
        return None
    header = HEADER.match(frame)
    if not header:
        return None
    width,height=map(int,header.groups())
    start=header.end()
    if not (800<=width<=1920 and 540<=height<=1080 and start+3*width*height==len(frame)):
        return None

    def pixel(x,y):
        i=start+(y*width+x)*3
        return frame[i:i+3]

    result=None
    offset=start
    for _ in range(97):
        offset=frame.find(NEEDLE,offset)
        if offset<0:
            return result
        i=offset-start
        offset+=len(NEEDLE)
        if i%3:
            continue
        top,left=divmod(i//3,width)
        top-=15
        left-=17
        if not (0<=left<=width-360 and 0<=top<=height-128):
            continue
        def p(x,y):
            return pixel(left+x,top+y)
        fixed=(
            (0,0,BORDER),(359,0,BORDER),(0,127,BORDER),(359,127,BORDER),
            (4,4,BACKDROP),(23,15,AMBER),(17,30,AMBER),(31,15,BACKDROP),
            (35,18,TEXT),(90,53,CARD),(269,53,CARD),
            (80,68,TEXT),(260,68,TEXT),(274,68,TEXT),(95,68,CARD),
        )
        if not all(p(x,y)==color for x,y,color in fixed):
            continue
        focus=(p(90,44),p(269,44),p(90,98),p(269,98))
        if focus==(FOCUS,TEXT,FOCUS,TEXT):
            reading=Reading(width,height,left,top,"READY")
        elif focus==(TEXT,FOCUS,TEXT,FOCUS):
            reading=Reading(width,height,left,top,"TABBED")
        else:
            continue
        if result is not None:
            return None
        result=reading
    return None  # Too many potential anchors in the frame.


def transitioned(before:Reading | None, after:Reading | None)->bool:
    """This compares pixels only; same-peer capture, approval and time are separate."""
    return (type(before) is Reading and type(after) is Reading
            and before.state=="READY" and after.state=="TABBED"
            and (before.width,before.height,before.left,before.top)
                ==(after.width,after.height,after.left,after.top))
