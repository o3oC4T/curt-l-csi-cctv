from pathlib import Path
import csv
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
root=Path(__file__).resolve().parent
for font in [Path('C:/Windows/Fonts/malgun.ttf'),Path('/mnt/c/Windows/Fonts/malgun.ttf')]:
    if font.exists():
        font_manager.fontManager.addfont(str(font))
        plt.rcParams['font.family']=font_manager.FontProperties(fname=str(font)).get_name()
        break
classes=['정상','보행 후 복귀','의자 배치 변경','조명 변경','카메라 가림']
labels=['정상','보행','의자','조명','가림']
with (root/'predictions.csv').open(encoding='utf-8-sig') as f: data=list(csv.DictReader(f))
fig,axes=plt.subplots(1,3,figsize=(10.5,3.9),layout='constrained')
for ax,k in zip(axes,['CSI','영상','결합']):
    m=np.zeros((5,5),dtype=int)
    for r in data:m[classes.index(r['condition']),classes.index(r[k])]+=1
    ax.imshow(m,cmap='Blues',vmin=0,vmax=5)
    for i,j in np.ndindex(m.shape):
        ax.text(j,i,str(m[i,j]),ha='center',va='center',color='white' if m[i,j]>=3 else '#243746')
    ax.set_xticks(range(5),labels);ax.set_yticks(range(5),labels)
    ax.set_title(f'{k}  ·  정분류 {np.trace(m)}/25')
    ax.set_xlabel('예측 조건')
axes[0].set_ylabel('실제 조작 조건')
fig.savefig(root/'센서별_혼동행렬.png',dpi=200)
