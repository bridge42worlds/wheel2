"""Draw the physical ring from the same checked wiring map as the monitor."""
from html import escape
from math import cos, radians, sin
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"server"))
from bmi_layout import CHANNELS, MAP_FILE, wheel_layout

OUT = ROOT/"docs"/"img"/"wheel1_map.svg"
INK, GREY, PAPER = "#142d46", "#466177", "#f3f6fa"
A, B = "#006a67", "#6740a6"


def render():
    rows = wheel_layout("from_supply")
    back = wheel_layout("to_supply")
    cells = json.loads(MAP_FILE.read_text(encoding="utf8"))["cells"]
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1340 834" width="1340" height="834">',
           '<title>Колесо 1 · 24 датчика BMI160</title>',
           '<desc>Место 1 у ввода питания. Шаг условный, 15 градусов. В таблице выводы SDA и SCL и адрес каждого датчика.</desc>',
           '<rect width="1340" height="834" fill="#f3f6fa"/>',
           '<g font-family="Segoe UI, Arial, sans-serif">']

    def text(x,y,s,size=20,color=INK,bold=False,align="start"):
        weight = 700 if bold else 400
        svg.append(f'<text x="{x:g}" y="{y:g}" text-anchor="{align}" font-weight="{weight}" font-size="{size}" fill="{color}">{escape(str(s))}</text>')

    def box(x,y,w,h,fill,r=12):
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" rx="{r}"/>')

    def pos(deg,r):
        return (331+r*sin(radians(deg)),399-r*cos(radians(deg)))

    def sector(start,end,r,width,col):
        x,y=pos(start,r)
        a,b=pos(end,r)
        svg.append(f'<path d="M{x:.2f},{y:.2f} A{r},{r} 0 0 1 {a:.2f},{b:.2f}" stroke-width="{width}" stroke="{col}" fill="none"/>')

    text(36,50,"Первое колесо",36,INK,True)
    text(338,49,"24 × BMI160    /    6 × XIAO ESP32-S3",22,GREY)
    text(1304,48,"МОНТАЖ   /   ОТ ВВОДА ПИТАНИЯ",17,GREY,True,"end")
    box(26,71,610,630,"white",22)
    box(655,83,659,618,"white",22)
    text(331,96,"ВВОД ПИТАНИЯ",16,"#904111",True,"middle")
    svg.append('<path d="M329 103h4v20h6l-8 12-8-12h6z" fill="#c85c13"/>')
    for k in range(6):
        agent = rows[4*k][0]
        sector(60*k+1,60*k+59,193,56,INK if agent!=25 else "#a54a0a")
        x,y = pos(60*k+30,195)
        text(x,y+7,f"№{agent}",18,"white",True,"middle")
    for _,ch,place in rows:
        t=(place-.5)*15
        name=CHANNELS[ch-1]
        color=A if name[0]=="A" else B
        sector(t-6.9,t+6.9,247,44,color)
        x,y=pos(t,246)
        text(x,y+8,place,22,"white",True,"middle")
        x,y=pos(t,286)
        text(x,y+6,name[0]+("+" if name.endswith("9") else "−"),18,color,True,"middle")
    text(331,356,"МЕСТА НА ОБОДЕ",17,GREY,True,"middle")
    text(331,412,"1 → 24",44,INK,True,"middle")
    text(331,448,"от питания",22,INK,False,"middle")
    text(331,483,"условный шаг 15°",17,GREY,False,"middle")
    text(684,125,"Распайка ячеек",27,INK,True)
    text(1285,123,"SDA / SCL",18,GREY,True,"end")
    for x,s in zip([717,818,921,1016,1086,1156,1226],["Агент","Шина A","Шина B","I","II","III","IV"]):
        text(x,172,s,17,GREY,True,"middle")
    for k in range(6):
        group=rows[4*k:4*k+4]
        agent=group[0][0]
        y=187+k*62
        box(676,y,616,56,"#fff1de" if agent==25 else "#f2f6fa",8)
        text(717,y+36,agent,23,INK,True,"middle")
        text(818,y+35,cells[k]["bus_A"].replace("/", " / "),18,INK,True,"middle")
        text(921,y+35,cells[k]["bus_B"].replace("/", " / "),18,INK,False,"middle")
        for j,(_,ch,_) in enumerate(group):
            name=CHANNELS[ch-1]
            text(1016+70*j,y+35,name,19,A if name[0]=="A" else B,True,"middle")
    text(686,591,"№25 начинает с B. У №22 и №23 такт шины A на D1.",19,"#93400b",True)
    text(686,632,"+   SA0 на 3,3 В     ·     0x69",19,INK,True)
    text(1007,632,"−   SA0 на GND     ·     0x68",19,INK,True)
    text(686,673,"Каналы прошивки",18,GREY)
    for j,name in enumerate(CHANNELS):
        text(860+111*j,673,f"{j+1}  {name}",18,A if name[0]=="A" else B,True)
    box(26,720,1288,93,INK,18)
    for x,seq,label in [(54,rows,"ОТ ПИТАНИЯ   /   1 → 24"), (692,back,"К ПИТАНИЮ   /   24 → 1")]:
        text(x,752,label,16,"#a2d9e9",True)
        text(x,790,"  →  ".join(str(a) for a,_,_ in seq[::4]),26,"white",True)
    svg.append('</g></svg>')
    return '\n'.join(svg)+'\n'


if __name__=="__main__":
    OUT.write_text(render(),encoding="utf-8",newline="\n")
