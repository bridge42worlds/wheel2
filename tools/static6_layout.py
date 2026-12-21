from pathlib import Path
import csv,re,subprocess,sys,zipfile
root=Path('docs')
nodes=[
 ('Опора колеса 1 у подшипника','Вибрация первой опоры'),
 ('Опора колеса 2 у подшипника','Вибрация второй опоры'),
 ('Отдельная стойка снаружи колеса 1 на высоте оси','Левый внешний контроль'),
 ('Симметричная стойка снаружи колеса 2 на высоте оси','Правый внешний контроль'),
 ('Основание под подушкой №8 без контакта с подушкой','Передача вибрации через основание'),
 ('Отдельная опора вдали от рамы, сначала в 1–2 м','Фон помещения')]
rows=[[f'M{i}',f'S{i}',p,goal,'A','D4 / GPIO5','D5 / GPIO6','GND','0x68','USB-C 5 В','Wi-Fi'] for i,(p,goal) in enumerate(nodes,1)]
with (root/'static6.csv').open('w',encoding='utf-8-sig',newline='') as f:
 c=csv.writer(f,delimiter=';')
 c.writerow(['MPU-6050','Метка ESP32','Место','Задача','Шина','SDA','SCL','AD0','Адрес','Питание XIAO','Передача'])
 c.writerows(rows)
p=Path('tools/layout3.template.html')
s=p.read_text(encoding='utf8')
start=s.index('<table><tr><th>MPU-6050')
end=s.index('</article>',start)
s=s[:start]+'''<table><tr><th>MPU-6050</th><th>ESP32</th><th>Место</th><th>Канал</th></tr>'''+''.join(f'<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>A · 0x68</td></tr>' for r in rows)+'''
</table><p>S1–S6 — метки шести свободных плат. №24 остаётся тестовой и запасной. Датчик №8 сохраняет отдельный канал. Модули S1–S6 не входят в группу из 12 передатчиков.</p>
<h2>Подключение каждой неподвижной точки</h2>
<svg viewBox="0 0 840 295" role="img" aria-label="Одна локальная шина на точку, питание USB-C, данные Wi-Fi">
<rect x="10" y="60" width="200" height="205" rx="15" fill="#e2f4ef"/>
<rect x="435" y="60" width="215" height="205" rx="15" fill="#e0edf5"/>
<g text-anchor="middle" fill="#1c4459" font-size="19" font-weight="bold"><text x="110" y="92">MPU-6050</text><text x="542" y="92">XIAO ESP32-S3</text><text x="323" y="92">5–15 см</text></g>
<g fill="#1a394c" font-size="17"><text x="32" y="131">SDA</text><text x="32" y="164">SCL</text><text x="32" y="197">GND + AD0</text><text x="32" y="230">VCC*</text><text x="455" y="131">D4 / GPIO5</text><text x="455" y="164">D5 / GPIO6</text><text x="455" y="197">GND</text><text x="455" y="230">3V3*</text></g>
<g stroke-width="3"><path d="M152 125H435" stroke="#008276"/><path d="M152 158H435" stroke="#bd7d1f"/><path d="M152 191H435" stroke="#19394b"/><path d="M152 224H435" stroke="#ad483b"/><path d="M542 60V31H426" stroke="#ad483b" fill="none"/><path d="M650 149H818" stroke="#007d76" stroke-dasharray="7 5"/></g>
<g fill="#163b53" font-size="17"><text x="195" y="37">Питание USB-C 5 В</text><text x="698" y="132">Wi-Fi</text><text x="672" y="178">Роутер → ПК</text></g></svg>
<p>* Для модуля, допускающего питание от 3,3 В. До подключения проверить маркировку, стабилизатор и подтяжки. Уровень линий SDA/SCL — 3,3 В. Не подавать 5 В на GPIO. Для других ESP32 сверить распиновку.</p>
<p>Плата рядом с датчиком, без нагрузки на его крепление. Удалённая точка получает местное питание. USB-кабель закрепить на стойке. Между точками не прокладывать общую I²C. <a href="static6.md">Подробный порядок монтажа</a>.</p>'''+s[end:]
p.write_text(s,encoding='utf8')
subprocess.run([sys.executable,'tools/layout3.py'],check=True)
p=root/'phase3_mount.md';s=p.read_text(encoding='utf8')
s=re.sub('Схема S1/S2/S3.*?другой канал либо отдельная плата\\.', 'Шесть свободных плат S1–S6 работают по одной на точку, №24 остаётся стендовой. Все MPU используют локальную шину A и адрес 0x68. [Подключение и контроль](static6.md).',s)
assert 'S1/S2/S3' not in s
p.write_text(s,encoding='utf8')
with zipfile.ZipFile(root/'phase3_mount.zip','w',zipfile.ZIP_DEFLATED) as z:
 for name in ['layout3.html','mount15.csv','mount16.csv','static6.csv','phase3_mount.md','static6.md']:z.write(root/name,name)
