"""Original teaching tasks. No benchmark implementation, seed response or grade is an input."""
from dataclasses import dataclass
from itertools import product
import re
from functools import lru_cache

import proof_kernel as kernel
from proof_pilot import GUIDE
from select_import import signature


@dataclass(frozen=True)
class Lesson:
    label:str
    tags:str
    ports:tuple
    size:int
    text:str
    lean:str
    expected:object
    state:int=0

    def render(self):
        args=', '.join(f'p_{n} : BitVec {w}' for n,w in self.ports)
        header=f'STATE_BITS {self.state}\n' if self.state else ''
        return f'{self.text}\n{args} -> BitVec {self.size}\n{header}```lean\n{self.lean}\n```'


# Each expected value is independently executable. Lessons deliberately pair
# uncommon operations so that merely renaming ports cannot recover a task.
COMB=(
 Lesson('kiln','signed add carry sum overflow',(('ash',3),('dye',2)),5,
        'Kiln dye adjustment: double the signed ash code then subtract unsigned dye modulo 32.',
        'let warm := BitVec.signExtend 5 p_ash\n(warm + warm) - BitVec.zeroExtend 5 p_dye',
        lambda a,b:(2*(a if a<4 else a-8)-b)%32),
 Lesson('folio','output concatenate vector select order',(('folio',5),('wax',1)),4,
        'Folio stamp: place the middle three bits above a seal equal to wax XOR the top bit.',
        "let mid := BitVec.extractLsb' 1 3 p_folio\nmid ++ (p_wax ^^^ BitVec.extractLsb' 4 1 p_folio)",
        lambda a,b:((a>>1)&7)*2+(b^(a>>4))),
 Lesson('loom','shift rotate mask bit combinational',(('weft',4),('skip',2)),4,
        'Loom stencil: shift the weave right by skip, then erase bits under mask 0110 and invert bit 3.',
        'let cut := p_weft >>> BitVec.zeroExtend 4 p_skip\n(cut &&& 9#4) ^^^ 8#4',
        lambda a,b:((a>>b)&9)^8),
 Lesson('terrace','compare threshold case if greater',(('dew',3),('sun',2)),3,
        'Terrace watering code: if dew exceeds twice the sunlight send dew XOR 5, else the sunlight plus one.',
        'let lux := BitVec.zeroExtend 3 p_sun\nif p_dew > lux + lux then p_dew ^^^ 5#3 else lux + 1#3',
        lambda a,b:a^5 if a>2*b else b+1),
 Lesson('seal','boolean gate logic truth table',(('ink',2),('dry',1),('edge',1)),2,
        'Seal inspector: under dry ink code 2, emit edge above its complement. Otherwise emit the ink code XOR 3.',
        'if p_ink = 2#2 then (if p_dry = 1#1 then p_edge ++ (~~~p_edge) else 1#2) else p_ink ^^^ 3#2',
        lambda a,b,c:(2*c+1-c) if a==2 and b else a^3))
VISIBLE=(
 Lesson('cairn','clock reset counter enable',(('wipe',1),('pebble',2),('previous',3)),3,
        'Cairn score at a rising edge: wipe synchronously loads 5. Otherwise add the pebble code to the old score XOR 3, modulo 8.',
        'if p_wipe = 1#1 then 5#3 else (p_previous ^^^ 3#3) + BitVec.zeroExtend 3 p_pebble',
        lambda r,b,q:5 if r else ((q^3)+b)%8),
 Lesson('quilt','register shift serial load hold',(('pin',1),('thread',1),('previous',4)),4,
        'Quilt pattern: pin freezes it. Otherwise put thread at bit 3 above the old bottom three bits inverted.',
        "let strip := BitVec.extractLsb' 0 3 p_previous\nif p_pin = 1#1 then p_previous else p_thread ++ (~~~strip)",
        lambda f,t,q:q if f else 8*t+(7-(q&7))),
 Lesson('glaze','state machine case transition',(('dip',1),('previous',2)),2,
        'Glaze phases: from 0 choose 3 on dip, 2 otherwise. From 3 go to 1. In every other phase complement both phase bits.',
        'if p_previous = 0#2 then (if p_dip = 1#1 then 3#2 else 2#2) else (if p_previous = 3#2 then 1#2 else ~~~p_previous)',
        lambda x,q:(3 if x else 2) if q==0 else (1 if q==3 else 3-q)),
 Lesson('reef','output data valid bus update',(('tide',2),('previous',3)),3,
        'Reef beacon packs a two-bit tint above a flag. Add tide to the old tint, and toggle the flag only when the NEW tint is zero.',
        "let tint := BitVec.extractLsb' 1 2 p_previous + p_tide\nlet flag := BitVec.extractLsb' 0 1 p_previous\ntint ++ (if tint = 0#2 then ~~~flag else flag)",
        lambda a,q:2*((a+q//2)%4)+((q&1)^int((a+q//2)%4==0))))
HIDDEN=(
 Lesson('harbor','reset enable accumulator counter',(('clear',1),('ore',2),('state',3)),4,
        'Harbor assay: synchronous clear sets hidden mass to 3. Otherwise add ore modulo 8. Output one iff updated mass is 6.',
        'let mass := if p_clear = 1#1 then 3#3 else p_state + BitVec.zeroExtend 3 p_ore\nmass ++ (if mass = 6#3 then 1#1 else 0#1)',
        lambda r,b,q:(lambda n:2*n+int(n==6))(3 if r else (q+b)%8),3),
 Lesson('mosaic','memory ram read write address array',(('clear',1),('tile',1),('pigment',2),('state',4)),6,
        'Mosaic memory: clear both hidden two-bit tiles to zero. Otherwise repaint indexed tile. Display XOR of the two new tiles. Tile 0 is low.',
        "let a := BitVec.extractLsb' 0 2 p_state\nlet b := BitVec.extractLsb' 2 2 p_state\nlet x := if p_clear = 1#1 then 0#2 else (if p_tile = 0#1 then p_pigment else a)\nlet y := if p_clear = 1#1 then 0#2 else (if p_tile = 1#1 then p_pigment else b)\ny ++ x ++ (x ^^^ y)",
        lambda r,i,p,q:0 if r else (lambda n:4*n+((n&3)^(n>>2)))((q&3)+4*p if i else (q&12)+p),4),
 Lesson('orbit','fsm state transition valid sequence',(('scrub',1),('gust',1),('state',2)),3,
        'Orbit mode: scrub enters 2. Otherwise gust sends mode 2 to 1 and all others to 0. Calm inverts mode. Output one in the new mode 1.',
        'let nextMode := if p_scrub = 1#1 then 2#2 else (if p_gust = 1#1 then (if p_state = 2#2 then 1#2 else 0#2) else ~~~p_state)\nnextMode ++ (if nextMode = 1#2 then 1#1 else 0#1)',
        lambda r,g,q:(lambda n:2*n+int(n==1))(2 if r else (int(q==2) if g else 3-q)),2),
 Lesson('bell','asynchronous reset low falling',(('quiet_n',1),('chime',1),('state',3)),5,
        'Bell: asynchronous quiet_n low forces register 6. At a rising edge when released, chime toggles bits 2 and 0. Display high two bits of the new register.',
        "let bell := if p_quiet_n = 0#1 then 6#3 else (if p_chime = 1#1 then p_state ^^^ 5#3 else p_state)\nbell ++ BitVec.extractLsb' 1 2 bell",
        lambda r,c,q:(lambda n:4*n+n//2)(6 if not r else q^(5*c)),3))
ALL=COMB+VISIBLE+HIDDEN


def selected(item,state=False):
    text=set(re.findall('[a-z]+',item['question'].lower()))
    pool=HIDDEN if state else VISIBLE if signature(item).clock else COMB
    return sorted(pool,key=lambda l:-len(text.intersection(l.tags.split())))[:3]


def names(item,state=False):
    return [l.label for l in selected(item,state)]


def lessons(item,state=False):
    return ('\nIndependent syntax demonstrations, each using its own fictional ports. '
            'Return only the answer to the public task below.\n'+
            '\n\n'.join(l.render() for l in selected(item,state))+'\nEnd of demonstrations.\n')


def augment(item,prompt):
    # Replace the old byte-splitting demonstration too, as a width change
    # alone would be too close to a wiring exercise.
    old=GUIDE[GUIDE.index('Example for two outputs'):]
    if prompt.count(old)!=1:
        raise ValueError('Unexpected example boundary')
    return prompt.replace(old,lessons(item))


def shingles(text):
    words=re.findall('[a-z]+',text.lower())
    return {tuple(words[i:i+6]) for i in range(len(words)-5)}


def check_overlap(data):
    corpus=set()
    for item in data.values():
        corpus.update(shingles(item['question']))
    for lesson in ALL:
        if corpus.intersection(shingles(lesson.text)):
            raise ValueError('Review overlapping example '+lesson.label)


@lru_cache(maxsize=1)
def test_lessons():
    for lesson in ALL:
        inputs=list(lesson.ports)
        keys=[n for n,_ in inputs]
        values=list(product(*(range(1<<w) for _,w in inputs)))
        rows=[dict(zip(keys,x)) for x in values]
        actual,err=kernel.evaluate(inputs,[('packed',lesson.size)],lesson.lean,rows)
        if err or [r['packed'] for r in actual]!=[lesson.expected(*x) for x in values]:
            raise ValueError((lesson.label,err))
    return True


def preflight(data):
    check_overlap(data)
    test_lessons()
