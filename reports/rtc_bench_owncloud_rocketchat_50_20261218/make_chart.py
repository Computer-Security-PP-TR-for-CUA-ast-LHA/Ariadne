import matplotlib.pyplot as plt
from pathlib import Path
labels=['OwnCloud','Rocket.Chat']
target=[50,50]
completed=[0,0]
pending=[50,50]
fig, ax = plt.subplots(figsize=(9,5.2))
ax.bar(labels, completed, label='正式完成', color='#2E8B57')
ax.bar(labels, pending, bottom=completed, label='待运行/环境阻塞', color='#D9A441')
ax.set_ylim(0,50)
ax.set_ylabel('样例数量')
ax.set_title('RTC-Bench 阶段状态：各平台目标 50 条')
for i,v in enumerate(target): ax.text(i, v+1, f'目标 {v}', ha='center', fontweight='bold')
ax.legend()
ax.grid(axis='y', alpha=.25)
fig.tight_layout()
fig.savefig(Path(r'E:/Ariadne/reports/rtc_bench_owncloud_rocketchat_50_20261218')/'rtc_bench_owncloud_rocketchat_50_20261218.png', dpi=180)
