// Every key is also used by the geometry, an annotation or a related-part link.
function makeCatalogue(){
 const cards=new Map(),draw=new Map(),groups=new Map();
 const putCard=(key,title,summary,fields,figures,items,related,section)=>{
  cards.set(key,{key,title,summary,fields,figures,items,related,section});
  if(!groups.has(section))groups.set(section,[]);
  groups.get(section).push(key);
 };
 const pic=(id,name,source,notice='',image=drawings[id])=>draw.set(id,{name,source,notice,image});
 const svg=(w,h,body)=>'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><rect width="100%" height="100%" fill="#f5fafb"/><g font-family="Segoe UI,Arial,sans-serif" fill="#153042">${body}</g></svg>`);
 const text=(x,y,str,size=24,color='#16384b',weight=600)=>`<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" fill="${color}">${str}</text>`;
 const box=(x,y,w,h,fill,stroke='none')=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="13" fill="${fill}" stroke="${stroke}" stroke-width="3"/>`;
 const path=(d,c)=>`<path d="${d}" fill="none" stroke="${c}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>`;
 const ink='#17394e',mint='#83f4d5',aqua='#007867',violet='#6441a3';
 const arch='Схема прежнего стенда. Расположение и режим питания новой обмотки ещё предстоит подтвердить.';
 pic('wheel1_map','Карта 24 датчиков','wheel1_map.svg');
 pic('wiring_motors','Питание и сигналы приводов','wiring_motors.svg · rig.json',swappedBridges?'По настройке рамы M1 подключён к B, M2 к A. На исходной схеме было наоборот.':'М1 на A, М2 на B.');
 pic('wiring_sensor_adxl355','Подключение ADXL355','wiring_sensor_adxl355.svg');
 pic('static_watch_flow','Обработка показаний','static_watch_flow.svg');
 pic('network','Сеть установки','network.svg','Общая схема сети проекта. Состав узлов зависит от серии.');
 pic('wiring_wheel_coil','Контур катушки','wiring_wheel_coil.svg',arch+' В проекте работа DRV8871 при 5,1 В отмечена как выход за паспортный диапазон.');
 pic('wiring_ina219_coil','Измерение тока катушки','wiring_ina219_coil.svg',arch);
 pic('bmiBench','Архивная схема четырёх BMI160','BMI160-4.png','Стендовый вариант с D4/D5. Номера на рисунке относятся к каналам прошивки. Для собранного колеса используй вкладку «Распайка».');
 function cellDrawing(i,j){
  const c=cells[i],start=i*4;
  let s=text(32,45,'Ячейка '+(i+1)+'    /    от ввода питания',30)+
   box(32,91,238,320,ink)+text(52,137,'Агент №'+c.id,30,'white')+text(52,170,'XIAO ESP32-S3',21,mint)+
   text(52,225,'SDA  /  SCL',21,'#cbdeec')+text(52,267,'A    '+c.a.replace('/','  /  '),25,mint)+
   text(52,313,'B    '+c.b.replace('/','  /  '),25,'#dfc6ff')+text(52,374,'2 шины I²C',22,'#cbdeec');
  for(const [k,pin] of c.pins.entries()){
   const y=108+k*94,isA=pin[0]==='A',hi=pin[2]==='9',col=isA?aqua:violet,x=isA?316:353;
   const yy=isA?258:305;
   s+=path(`M270 ${yy} H${x} V${y} H410`,col)+box(410,y-37,524,79,j===k?'#d0f7eb':'white',j===k?aqua:'#cedfe6')+
    text(428,y-4,'Место '+(start+k+1)+'    ·    BMI160',23)+text(760,y-4,pin+'   0x'+pin.slice(1),23,col)+
    text(428,y+25,'SA0 → '+(hi?'3V3 модуля':'GND'),21,col)+text(731,y+25,isA?c.a:c.b,21,ink);
  }
  s+='<circle cx="316" cy="258" r="6" fill="'+aqua+'"/><circle cx="353" cy="305" r="6" fill="'+violet+'"/>';
  return svg(968,520,s+text(32,462,'A и B — отдельные пары SDA / SCL. Все места указаны от ввода питания.',21,ink,400)+
    text(32,497,'На схеме модуля CS соединён с его 3V3. Для адреса 0x69 туда же идёт SA0.',21,ink,400));
 }
 const summaryDiagram=(key,title,src,left,rows,notice='')=>{
  let h=rows.length*90+117;
  let s=text(32,45,title,29)+box(32,76,263,h-108,ink)+text(50,h/2+12,left[0],25,'white')+text(50,h/2+51,left[1],20,mint);
  rows.forEach(([name,detail],i)=>{
   const y=116+i*90;
   s+=path(`M295 ${h/2+20} H332 V${y} H370`,aqua)+box(370,y-38,582,76,'#fff','#c4dce2')+
     text(392,y-5,name,23)+text(392,y+23,detail,20,aqua,500);
  });
  pic(key,title,src,notice,svg(984,h,s));
 };
 summaryDiagram('bus','Шина первого колеса','bmi-bench-2026-12-26.md',['3,3 В','Стенд 26 декабря'],[
  ['6 × XIAO ESP32-S3','№'+cells.map(c=>c.id).join('  →  №')],['24 × BMI160','Четыре датчика на каждом агенте'],['2 × 470 мкФ','В середине и на конце шины']
 ],'Зафиксированная конфигурация стенда. В этой схеме не показана разводка питающих контактов плат.');
 summaryDiagram('mechanism','Передача вращения','spec.md · wiring.md',['36GP-555','Мотор и редуктор'],[
  ['Муфта','Связывает выход редуктора с валом'],['Вал и опоры','Ø8 мм · две опоры в модели'],['Диск и обод','Диск Ø300 мм · гофра с ячейками']
 ],'Эскиз узлов модели. Размеры креплений в натуре могут отличаться.');
 summaryDiagram('stationary','Контроль статики','bmi_windows.md',['Центр','№8 · ADXL355'],[
  ['Основной канал','Неподвижная опора между колёсами'],['План · четыре точки','Отдельная ячейка из четырёх BMI160'],['Привязка','Место и ориентация фиксируются при монтаже']
 ]);
 const drive='Приводы и рама',rim='Обод и питание',scope='Неподвижные датчики',wheel='Колёса и измерение',sensors='Ячейки первого колеса';
 const pins=bridgeOrder.map(b=>b+' · '+bridgePins(b)),motFig=['wiring_motors'],coilFig=['wiring_wheel_coil','wiring_ina219_coil'];
 putCard('mot','Агент моторов №10','Одна плата на неподвижной раме управляет двумя независимыми приводами.',
  [['Контроллер','XIAO ESP32-S3'],['Мотор 1',pins[0]],['Мотор 2',pins[1]],['ШИМ','20 кГц'],['Связь','Команда MOT от сервера']],motFig,['xiao','bridge','dc'],['bridge1','bridge2','step5','input12'],drive);
 for(let i=0;i<2;i++){
  const n=i+1,m='motor'+n,b='bridge'+n;
  putCard(m,'Мотор '+n+' · 36GP-555','Щёточный мотор с планетарным редуктором. Скорость на стенде оценивают по датчикам обода.',
   [['Колесо',n],['Мост',pins[i]],['Напряжение','12 В'],['Редуктор','112 об/мин по спецификации'],['Энкодер','Отсутствует']],
   [...motFig,'mechanism'],['motor','shaft'],[b,'mot','coupler','wheel'+n],drive);
  putCard(b,'Мост '+bridgeOrder[i]+' · мотор '+n,'Силовой канал DRV8871 между платой №10 и двигателем.',
   [['IN1 / IN2',bridgePins(bridgeOrder[i])],['OUT1 / OUT2','Мотор '+n],['VM','12 В'],['Управление','ШИМ 20 кГц']],motFig,['bridge','motor'],['mot',m,'input12'],drive);
 }
 putCard('step5','DC-DC агента №10','Преобразователь на раме питает управляющую плату.',[['Вход','12 В'],['Выход','5 В'],['Цепь питания','1N5819 → 5V агента']],motFig,['dc','diode','xiao'],['mot','input12'],drive);
 putCard('input12','Вход питания рамы','Один источник питает оба моста и преобразователь агента №10.',
  [['Напряжение','12 В'],['У мостов','470 мкФ'],['Общий провод','Звезда у источника']],motFig,['cap','dc'],['mot','step5'],drive);
 for(const [key,title,desc,items] of [
  ['frame','Неподвижная рама','Несёт моторы, опоры валов и панель агента №10. Место панели в модели условное.',['frame']],
  ['shaft','Вал и опоры','В модели каждый вал проходит через две опоры. Диаметр вала 8 мм.',['shaft']],
  ['coupler','Муфта','Передаёт вращение от выходного вала редуктора на вал колеса.',['frame','shaft']]]){
  putCard(key,title,desc,[['Приводы','Два независимых'],['Расстояние дисков','45 см в модели']],['mechanism','wiring_motors'],items,['motor1','motor2','mot'],drive);
 }
 putCard('wheel1','Колесо 1','Подтверждённый порядок ячеек от ввода питания.',[['Агенты',cells.map(c=>c.id).join(' → ')],['Датчики','24 × BMI160'],['Шаг','15° в модели'],['Мотор',pins[0]]],['wheel1_map','bus','mechanism'],['alu','xiao'],['agent0','window','coil','bus','motor1'],wheel);
 putCard('wheel2','Колесо 2','Зеркальная компоновка в макете. Датчики и порядок ячеек второго колеса пока не подтверждены.',
  [['Мотор',pins[1]],['Диск в модели','Ø300 мм'],['Карта датчиков','Ожидает сборки']],['mechanism','wiring_motors'],['alu','motor'],['motor2','mot'],wheel);
 putCard('window','Верхнее окно 18°','Геометрия при идеальной укладке. Подсветка показывает угловое положение в модели, ускорение здесь не измеряется.',
  [['Границы','±9° от верха'],['Шаг','15°'],['Перекрытие','3°'],['При 74 об/мин','40,54 мс на проход']],['wheel1_map'],[],['wheel1','agent0'],wheel);
 putCard('mount','Крепление обода','Клипсы удерживают гофру на диске. Шаг и форма креплений на макете условны.',[['Диск','Ø300 мм'],['Гофра','Около Ø35 мм в модели']],['mechanism','wheel1_map'],['alu'],['conduit','frame'],wheel);
 putCard('conduit','Разрезная гофра','Внутри размещены шина, контроллеры, датчики и конденсаторы первого колеса.',
  [['Диаметр в модели','Около 35 мм'],['Ячейки','6 по 4 датчика']],['wheel1_map','bus'],[],['wheel1','bus','cap','coil'],rim);
 for(const [id,name,summary,items] of [
  ['bus','Шина датчиков','Питание датчиков и агентов первого колеса общее. Линии данных I²C локальны для каждой ячейки.',['xiao','cap']],
  ['cap','Конденсаторы шины','В опытной сборке два конденсатора стоят в середине и на конце шины.',['cap']],
  ['power','Проводка диска','Питание измерительной шины и обмотки разделено. Маршруты проводов в 3D условны.',['box','dc']],
  ['dc','DC-DC шины обода','Преобразователь питания датчиков и агентов. Точное исполнение узла на колесе требует сверки.',['dc']],
  ['battery','Батарея измерительной шины','В стойке диска смоделирован отдельный блок питания агентов и датчиков.',['box','battery']]]){
  putCard(id,name,summary,[['Шина стенда','3,3 В'],['Конденсаторы','2 × 470 мкФ'],['На индикаторе','Около 3,26 В на стенде'],['Ток батареи','Не измерялся']],['bus','wheel1_map'],items,['bus','battery','dc','cap','coil'],rim);
 }
 for(const [id,name,items] of [
  ['coil','Медная обмотка',['copper','bridge']],['coilAgent','Агент катушки',['xiao','ina']],['coilBridge','Мост катушки',['bridge']],['coilBattery','Батарея катушки',['battery','box']]]){
  putCard(id,name,'Контур обмотки питается отдельно. В модели он показан по предыдущей сборке.',[['Питание по схеме','2 × 18650 и свой DC-DC'],['Канал управления','D0 / D1'],['Контроль тока','INA219 в цепи катушки']],coilFig,items,['coilAgent','coilBridge','coilBattery','coil'],rim);
 }
 putCard('witness','Свидетель №8 · ADXL355','Главный неподвижный датчик на оси между колёсами.',[['Интерфейс','I²C · 0x1D'],['SDA / SCL','D4 / D5'],['SCLK и ASEL','На GND по схеме модуля'],['Питание агента','Повербанк · USB-C']],['wiring_sensor_adxl355','static_watch_flow'],['witness','xiao'],['support','usb','stations'],scope);
 putCard('support','Мягкая опора','Независимая опора центрального свидетеля. Расположение повторяет стенд, размеры приблизительные.',[['Датчик','ADXL355'],['Положение','По центру между дисками']],['stationary','wiring_sensor_adxl355'],['witness'],['witness','stations'],scope);
 putCard('usb','Повербанк свидетеля','Отдельное питание неподвижного агента №8.',[['Соединение','USB-A → USB-C'],['Измерение','ADXL355']],['wiring_sensor_adxl355'],['xiao','witness'],['witness'],scope);
 putCard('stations','Дополнительная статика','Планируемые точки контроля. Точное расположение и каналы ещё не закреплены.',[['Вариант','4 × BMI160'],['Основной свидетель','№8 · ADXL355']],['stationary','static_watch_flow'],[],['witness','support'],scope);
 putCard('aerial','Внешние антенны','Антенны на диске показаны условно. После монтажа обмотки потребуется повторная проверка связи.',[['Диапазон','2,4 ГГц']],['network'],['xiao'],['mot'],rim);
 for(const [i,c] of cells.entries()){
  const numbers=c.pins.map((_,j)=>4*i+j+1),agent='agent'+i;
  const figures=(key,j)=>{
   pic(key,'Распайка №'+c.id,'Карта первого колеса · BMI160-4.png','',()=>cellDrawing(i,j));
   return [key,'wheel1_map','bmiBench'];
  };
  putCard(agent,'Агент №'+c.id+' · ячейка '+(i+1),'XIAO ESP32-S3 и четыре соседних BMI160. Места пронумерованы от ввода питания.',
   [['Плата','XIAO ESP32-S3'],['A · SDA / SCL',c.a],['B · SDA / SCL',c.b],['По ободу',c.pins.join(' → ')],['Места',numbers.join(' · ')]],
   figures(agent,-1),['xiao'],[...numbers.map(n=>'sensor'+n),'aerial'+i,'bus'],sensors);
  putCard('aerial'+i,'Антенна агента №'+c.id,'Внешняя антенна XIAO ESP32-S3. Привязка к ближайшей ячейке в макете условная.',
   [['Частота','2,4 ГГц'],['Ячейка',i+1]],['network','wheel1_map'],['xiao'],[agent,'wheel1'],sensors);
  for(const [j,pin] of c.pins.entries()){
   const n=numbers[j],key='sensor'+n,address='0x'+pin.slice(1),[sda,scl]=(pin[0]==='A'?c.a:c.b).split('/');
   putCard(key,'BMI160 · место '+n,'Агент №'+c.id+'   /   ячейка '+(i+1)+'   /   канал '+pin,
    [['SDA / SCL',sda+' / '+scl],['Адрес I²C',address],['SA0',pin.endsWith('9')?'3V3 модуля':'GND'],['CS по схеме','3V3 модуля'],['Запись','X, Y, Z · 16 бит'],['Режим стенда','±8 g · 1600 Гц']],
    figures(key,j),[],[agent,'sensor'+((n+22)%24+1),'sensor'+(n%24+1),'window'],sensors);
  }
 }
 return {cards,draw,groups};
}
