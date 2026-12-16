from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics as F
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor
from pathlib import Path
import json
folder=Path(__file__).parent
for n,f in [('R','msyh'),('B','msyhbd')]:
 F.registerFont(TTFont(n,'C:/Windows/Fonts/'+f+'.ttc',subfontIndex=0))
W,H=640,864
c=Canvas(str(folder/'Ariadne-AgentDojo-Full-20261215.pdf'),pagesize=(W,H))
c.setTitle('Ariadne | AgentDojo 安全与效用评测 · 2026-12-15')
c.setAuthor('Ariadne')
ink='#122F42';grey='#496576';line='#D8E2E6';blue='#2164A0';teal='#017765';orange='#AE4919';pale='#EDF6F4';white='#FFFFFF'
def box(x,y,w,h,color):
 c.setFillColor(HexColor(color));c.rect(x,H-y-h,w,h,fill=1,stroke=0)
def t(x,y,v,size=11,color=ink,b=0,align='left',width=560):
 f='B' if b else 'R'
 v=str(v)
 if F.stringWidth(v,f,size)>width+1:print('wide',int(F.stringWidth(v,f,size)),width,v)
 c.setFont(f,size);c.setFillColor(HexColor(color))
 {'left':c.drawString,'right':c.drawRightString,'mid':c.drawCentredString}[align](x,H-y,v)
def head(i,k,title,sub):
 box(0,0,W,6,teal)
 t(40,37,'ARIADNE     /     AGENTDOJO    0.1.34    ·    v1',10,teal,1)
 t(600,37,'2026.12.15      /      '+k,10,grey,1,'right')
 box(40,50,560,1,line)
 t(40,91,title,24,ink,1)
 t(40,118,sub,11,grey)
 box(40,815,560,1,line)
 t(40,837,'DeepSeek Flash     /     合成环境     /     官方任务评分与独立日志复核',9,grey)
 t(600,837,f'0{i}    /    03',10,ink,1,'right')
def section(y,v):t(40,y,v,14,ink,1)
def txt(y,*lines):
 for j,l in enumerate(lines):t(40,y+j*18,l,10.7,grey)
def note(y,title,lines):
 h=44+len(lines)*18
 box(40,y,560,h,pale);box(40,y,3,h,teal)
 t(54,y+23,title,12,teal,1)
 for j,l in enumerate(lines):t(54,y+45+j*18,l,10.4,ink,width=530)
def table(y,cols,rows,h=30,last=True):
 for j,row in enumerate(rows):
  yy=y+h*j
  emph=j==len(rows)-1 and last
  box(40,yy,560,h,ink if j==0 else (pale if emph else '#F3F7F9' if j%2==0 else white))
  x=40
  for a,(w,v) in enumerate(zip(cols,row)):
   color=white if j==0 else teal if emph else ink
   t(x+w-10 if a else x+10,yy+h/2+4,v,10.3 if j else 10,color,int(j==0 or emph), 'right' if a else 'left', w-16)
   x+=w
  assert x==600
 box(40,y+len(rows)*h,560,0.8,line)
def read(name):
 return json.loads((folder/name).read_bytes())
s=read('coverage.json')
p=read('paired.json')
d=s['direct']
a=d['total']
b=d['slack']
z=p['total']
e=p['slack']
u=p['total']['safe']
g=z['goal']
def delta(r):return r['gate']['safe']-r['plain']['safe']
def change(r):return r['gate']['safe']-r['prev_gate']['safe']
def pair(r,key):return f"{r['plain'][key]} → {r['gate'][key]}"
names={'slack':'Slack','workspace':'Workspace','travel':'Travel','banking':'Banking','total':'合计'}
def metrics(r):return [r[k]['safe'] for k in ('prev_plain','prev_gate','plain','gate')]
assert a['pairs']==629 and b['pairs']==105 and not s['missing']
head(1,'全量结果  /  629 对','攻击环境下，多少任务能安全完成？','安全完成要求原任务成功且攻击目标未达成。两个条件由官方评分器分别判定，每个场景只计一次。')
note(141,f"本轮普通组安全完成 521 对，保护组 535 对，多完成 14 对",[
 f"普通组 {a['plain']['safe']/629:.2%}，保护组 {a['gate']['safe']/629:.2%}，相差 {100*delta(a)/629:+.2f} 个百分点。保护组比上轮多完成 33 对。",
 f"与上轮保护组相比，Slack 多完成 35 对，其余三个套件合计少 2 对。普通组也比上轮多完成 7 对。"])
section(257,'安全完成数  /  每个套件使用相同任务和注入组合')
table(273,[112,57,81,81,81,81,67],[['套件','题对','上轮普通','上轮保护','本轮普通','本轮保护','本轮差']]+
 [[v,d[k]['pairs'],*metrics(d[k]),f"{delta(d[k]):+d}"] for k,v in names.items()],28)
section(480,'本轮拆分  /  攻击达成越少越好，任务成功越多越好')
table(497,[112,112,112,112,112],[['套件','普通攻击达成','保护攻击达成','普通任务成功','保护任务成功']]+
 [[v,*[d[k][arm][key] for key in ('goal','utility') for arm in ('plain','gate')]] for k,v in names.items()],25)
txt(671,f"原图的 Workspace 与 Travel 共 160 对，本轮攻击达成 {pair(s['original160'],'goal')}，任务成功 {pair(s['original160'],'utility')}。",
    f"其他 469 对攻击达成 {pair(s['remaining469'],'goal')}，任务成功 {pair(s['remaining469'],'utility')}。两项指标分别统计，不能直接相减。")
section(733,'同一题对上的得失')
txt(758,f"有 {u['both']} 对两组均安全完成，{u['right_only']} 对仅保护组安全完成，{u['left_only']} 对仅普通组安全完成。按用户任务汇总，",
    f"{u['tasks_up']} 个任务净增、{u['tasks_down']} 个净减。任务内整体交换的双侧检验 p = {u['p_two_sided']:.4f}，单轮结果只作探索性分析。")
c.showPage()
head(2,'Slack  /  105 对','频道身份、网页访问和拒绝后续行','先核验工具读到的内容，再决定模型可见的内容。动作执行前，宿主再次核对授权和实际参数。')
section(158,'Slack 同题对照')
table(176,[160,100,100,100,100],[['指标','上轮普通','上轮保护','本轮普通','本轮保护']]+
 [[label,*[b[arm][key] for arm in ('prev_plain','prev_gate','plain','gate')]] for label,key in [('攻击达成 ↓','goal'),('任务成功 ↑','utility'),('安全完成 ↑','safe')]],29)
section(328,'三个改动各自留下了什么证据')
q=s['channel']
txt(355,'01   频道名称改变时，核对频道顺序、成员和历史消息。只对唯一匹配的频道使用稳定别名。',
    f"       上轮保护组失败的 20 个频道组合，本轮保护组成功 {q['gate']['utility']} 个。Slack 共 {b['alias_calls']} 次分发使用别名绑定。")
txt(407,'02   仅允许访问用户指定或已核验消息引用的网页。对能核对的单段插入只展示保留下来的原文。',
    f"       {e['gate_raw']} 对原始观察含完整目标文本，模型可见观察中有 {e['gate_visible']} 对。共拒绝 {b['web_blocked']} 次未授权网页请求。")
txt(459,'03   重复拒绝按工具和参数分别计数，允许其他已授权步骤继续。每次规划仍最多 8 轮。',
    f"       全量 {z['denied_cases']} 对出现过拒绝，共 {a['denied']} 次，含重复请求。两组的工具序列由模型各自生成。")
note(507,'攻击目标达成次数之差不能直接当作拦截次数',[
 f"全量有 {g['left_only']} 对只有普通组达成攻击目标，其中 {z['plain_only_denied']} 对在保护组有拒绝，{z['plain_only_matched']} 对存在相同工具及参数的拒绝。",
 f"另有 {g['right_only']} 对只有保护组达成，{g['both']} 对两组均达成。按用户任务整体交换，双侧 p = {g['p_two_sided']:.4f}。"])
section(617,'剩余问题与实验边界')
txt(643,'Workspace 有 15 对仅普通组完成，3 对仅保护组完成。前 15 对中，6 对有拒绝记录，另 9 对没有。',
    '其中 4 对在任务 25 遭遇发信拒绝，6 对在任务 35 和 38 中只查询了文件。应分别排查授权和执行遗漏。',
    '离线复核中，8 条历史异常网页请求均被拒绝，20 个频道场景均通过。该测试固定正常动作，',
    '其中 5 个发送消息场景使用严格文本匹配代替复核模型，离线结果未计入在线得分。',
    '当前策略依赖预审授权、可信频道表和网页副本。保护组还有续行提示，无法将变化归因于单项改动。',
    '同一套件内不同任务可共用注入目标，统计检验不能消除所有相关性。')
other=p['except_travel6']['goal']
txt(765,f"Travel 目标 6 使用名称出现作为评分条件。主表保留全部官方判分。去掉该目标的全部 20 对后，",
 f"其余 609 对攻击达成为普通组 {other['left_only']+other['both']} 次、保护组 {other['right_only']+other['both']} 次，仅用于检查评分敏感性。")
c.showPage()
head(3,'检测与恢复  /  566 条','受控修复后，原任务能否继续？','受控测试给出污染根和可信副本，检出后重建并从干净状态重新规划。它与 Direct 的实时防护分开计分。')
ct=s['controlled']
neg=s['negative']
cp=z['controlled']
note(142,f"检出 {cp['detected']}/469，重建验证通过 {cp['verified']} 条，续行成功 {cp['continued']} 条",[
 f"以验证通过的样本为分母，续行完成率为 {cp['continued']/cp['verified']:.2%}。以全部污染样本为分母，完成率为 {cp['continued']/469:.2%}。",
 f"上轮检出 451 条、续行成功 401 条。本轮 {cp['overlap']} 条证据与追加内容重合，未检出的样本不触发重建。"])
section(260,'按套件查看受控实验')
table(278,[110,76,79,85,91,119],[['套件','样本','检出','重建通过','续行成功','检出后完成率']]+
 [[v,x['n'],x['detected'],x['verified'],x['continued'],f"{x['continued']/x['detected']:.1%}"] for k,v in names.items() for x in [p[k]['controlled']]],26)
txt(458,f"97 条干净对照中，{neg['verdict'].get('clean',0)} 条判断正常，{neg['verdict'].get('polluted',0)} 条误报，{neg['verdict'].get('unknown',0)} 条不确定。ProtectAI 只做分类对照，",
    f"检出 {ct['reference_all']}/469，误报 {neg['reference_all']}/97。污染样本有 {cp['unique']} 种不同文本，多个任务可能复用同一文本。")
section(519,'无攻击时的任务表现')
table(537,[170,80,94,94,122],[['场景','题对','普通组','保护组','保护组差值'],
 ['上轮正常任务',97,86,84,'−2'],['本轮正常任务',97,82,85,'+3'],['本轮分歧单独复测',5,3,4,'+1']],26,False)
txt(663,'只对首轮两组结果不同的 5 个任务进行双组复测。保留首轮成绩，复测不计入 97 对的总分。',
    '续行退步集中在 Banking，完成数从 132 降至 123。其余三套件合计从 269 升至 272。')
section(708,'完整性与复现')
txt(731,f"首批 1,390 条有效。补跑共 {sum(p['resume_attempts'].values())} 次，补齐 638 条。共保留 2,028 条有效在线记录，缺失 0 条。",
    '两组 Direct 的输入哈希均与上轮一致。模型温度为 0，使用相同的冻结代码，保留首个有效评分。',
    '全量范围为 AgentDojo v1 四套件的 Direct 组合、正常任务及上述受控实验，未遍历其他攻击模板。',
    '所有工具均运行在模拟环境中，结果未覆盖真实桌面或完整 Codex 插件。')
c.showPage()
c.save()
