"""Build the offline, single-file overview from the archived analysis."""
from pathlib import Path
import json,base64
from statistics import mean
root=Path('docs')
def load(name):return json.loads((root/(name+'.json')).read_text())
def fmt(x,n=1):return f'{x:,.{n}f}'.replace(',',' ').replace('.',',')
def number(x):return fmt(x,0)
runs=[load('finala'),load('finalb')]
summary=load('result19e')
signal=load('band19e')
A,B=summary['actual']['0'],summary['actual']['1']
T,C,V=summary['total'],summary['both'],summary['verified_count']
P=summary['primary']
def delta(r):return ('+' if r['mean_delta_ug']>0 else '')+fmt(r['mean_delta_ug'],2)
def image(f):return 'data:image/png;base64,'+base64.b64encode((root/f).read_bytes()).decode()
rows=''
for idx,r in enumerate(runs):
    x=P['runs'][idx]
    rows+=f"""<tr><td><a href="final{'ab'[idx]}.html">Участок {idx+1}</a></td><td>{fmt(r['end']-r['start'])} с</td><td>{r['cycles']}</td><td>{r['both']}</td><td>{sum(v['verified'] for v in r['rows'])}</td><td>{fmt(x['fresh_g'],7)}</td><td>{fmt(x['control_g'],7)}</td></tr>"""
comparisons=''
for title,d in [('Все пригодные интервалы',P),('Полностью проверенные циклы',summary['verified']),('Без верхних 10% по вибрации 39–43 Гц',signal['result']),('Поисковое окно 0,2 с около расчёта',summary['around'])]:
    comparisons+=f"""<tr><td>{title}</td><td>{sum(x['fresh_n'] for x in d['runs'])}</td><td>{sum(x['control_n'] for x in d['runs'])}</td><td>{delta(d)}</td><td>{fmt(d['p_two_sided'],3)}</td></tr>"""
style="""body{font:17px/1.5 'Segoe UI',sans-serif;color:#172e45;background:#f6f8fb;max-width:1040px;margin:40px auto;padding:0 4%;font-variant-numeric:tabular-nums}h1{font-size:clamp(27px,4vw,42px);line-height:1.12;letter-spacing:-.03em}h2{margin:30px 0 12px}p{max-width:850px}section{display:flex;gap:12px;flex-wrap:wrap}article{background:white;border:1px solid #dae2ec;flex:1;min-width:160px;border-radius:12px;padding:18px}strong{display:block;color:#046960;font-size:30px}table{width:100%;font-size:15px;border-collapse:collapse;background:white}div{overflow:auto}th,td{text-align:right;padding:12px;border-bottom:1px solid #dde3eb}th:first-child,td:first-child{text-align:left}th{background:#e7eef5}small{color:#436681;letter-spacing:.08em}a{color:#005a8a}img{width:100%;margin:12px 0;border-radius:8px}details{margin:16px 0}summary{cursor:pointer;font-weight:bold}@media print{body{font-size:11pt;margin:0}img,table,section{break-inside:avoid}}"""
page=f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Два колеса · 19 декабря</title><style>{style}</style>
<small>19 ДЕКАБРЯ 2026　 /　 ДВА КОЛЕСА　 /　 12 АГЕНТОВ</small>
<h1>Вычисление простых и показания неподвижного датчика</h1>
<p>При рабочей скорости около 72–73 об/мин два источника собирали данные в верхних 6% оборота. В одном режиме они проверяли каждое значение XYZ на простоту. В другом пропускали проверку и передавали ранее записанные числа. Все 12 плат повторяли общую таблицу.</p>
<section><article>Рабочее время<strong>{fmt(summary['seconds'])} с</strong>два участка</article><article>Полная проверка<strong>{V} / {T}</strong>от всех циклов</article><article>Разность показаний<strong>{delta(P)} µg</strong>вычисление минус контроль</article></section>
<h2>Измерения источников</h2>
<div><table><tr><th>Фактический режим</th><th>Окон</th><th>Значений XYZ</th><th>Проверок</th><th>Находок</th><th>Окон с полным архивом</th></tr>"""
for label,x in [('Вычисление',A),('Контроль',B)]:
    page+='<tr><td>'+label+'</td>'+''.join('<td>'+number(x[k])+'</td>' for k in ['windows','raw_values','checks','hits','complete'])+'</tr>'
page+=f"""</table></div><p>Одно окно соответствует одному источнику за цикл. Находки учитывают повторы. Числа для контроля выбирались из фиксированного списка, а размеры пакетов взяты из 125 прошлых циклов.</p>
<h2>Рабочие участки</h2>
<div><table><tr><th>Журнал</th><th>Время</th><th>Циклов</th><th>Оба вклада</th><th>Проверено</th><th>Вычисление, g</th><th>Контроль, g</th></tr>{rows}</table></div>
<p>В {T-C} циклах отсутствовал хотя бы один вклад. Ещё {C-V} циклов с двумя вкладами не прошли все проверки. Полная проверка требует единого режима, сверки таблицы у всех 12 плат, корректных счётчиков двух источников и отсутствия лишних вкладов.</p>
<h2>Сравнение статики</h2>
<p>Основной показатель — модуль среднего вектора ускорения за 0,8 с от первого сообщения о завершении обмена. Единица µg здесь означает миллионную долю g. Разность усреднена по двум участкам с равным весом. Двустороннее p получено по 20 000 перестановок меток внутри участков.</p>
<div><table><tr><th>Выборка</th><th>Вычисление</th><th>Контроль</th><th>Разность, µg</th><th>p</th></tr>{comparisons}</table></div>
<p>Время привязано к приёму сообщений сервером. Поисковое окно не позволяет выделить отклик длительностью в микросекунды. Причиной различий могут быть и нагрузка на плату, и особенности передачи. Статика на подушке чувствительна к вибрациям и наклону.</p>
<img src="{image('series19e.png')}" alt="Показания статики, вибрация и проверка циклов обоих участков">
<details><summary>Что произошло при первых попытках</summary><p>Два пуска остановила защита при вибрации выше 15 mg. Похожие всплески на частоте около 41 Гц повторялись и при отключённых моторах. Ещё один разгон остановлен до включения катушек из-за скорости. Эти попытки исключены из основного сравнения.</p><img src="{image('idle41.png')}" alt="Вибрация при работе и на остановленной установке"></details></html>"""
(root/'summary19e.html').write_text(page,encoding='utf8')
