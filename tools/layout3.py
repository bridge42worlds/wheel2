from pathlib import Path
import csv, json
from collections import Counter
root=Path("docs")
plans={}
agents=[[6,20,3,11,5,12],[14,18,15,16,17,19]]
for n in (15,16):
    allrows=[]
    for wi,group in enumerate(agents,1):
        angles=([[336,0,24],[48,72],[96,120,144],[168,192],[216,240,264],[288,312]]
                if n==15 else [[337.5,0,22.5],[45,67.5],[90,112.5,135],[157.5,180,202.5],[225,247.5],[270,292.5,315]])
        rows=[]
        for j,(node,aa) in enumerate(zip(group,angles)):
            for idx,phi in enumerate(aa):
                icm=(phi==0)
                if len(aa)==3: bus,addr=[('B','0x68'),('A','ICM' if icm else '0x68'),('B','0x69')][idx]
                elif j==1: bus,addr='B',['0x68','0x69'][idx]
                else:bus,addr=['A','B'][idx],'0x68'
                rows.append(dict(w=wi,id=node,center=j*60,phi=phi,model='ICM-42688-P' if icm else 'BMI160',bus=bus,address=addr))
        rows.sort(key=lambda x:x['phi'])
        for i,row in enumerate(rows):
            assert abs((rows[(i+1)%n]['phi']-row['phi'])%360-360/n)<1e-6
            row['label']=f'W{wi}-{i:02d}'
            row['hz']=1000 if i==0 else 1600
        assert len({(r['id'],r['bus'],r['address']) for r in rows})==n
        assert sum(r['hz'] for r in rows)==1000+(n-1)*1600
        allrows.extend(rows)
    assert Counter(x['model'] for x in allrows)=={'ICM-42688-P':2,'BMI160':2*n-2}
    plans[n]=allrows
    with (root/f'mount{n}.csv').open('w',encoding='utf-8-sig',newline='') as f:
        c=csv.writer(f,delimiter=';')
        c.writerow(['Колесо','Метка','Агент','Угол агента, град','Угол датчика, град','Модель','Шина','Адрес I2C','Цель, Гц'])
        for r in allrows:c.writerow([r['w'],r['label'],r['id'],r['center'],str(r['phi']).replace('.',','),r['model'],r['bus'],r['address'] if r['address']!='ICM' else 'Проверить на плате',r['hz']])
html=Path('tools/layout3.template.html').read_text(encoding='utf8')
(root/'layout3.html').write_text(html.replace('DATA_PLAN',json.dumps(plans)),encoding='utf8')
