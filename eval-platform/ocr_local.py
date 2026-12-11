"""Local PP-OCRv6 tiny adapter shared by full screenshot replay and OCR checks."""
from pathlib import Path
import base64,json,subprocess,os,shutil
import store as db
ROOT=db.BASE/'ocr_runtime'
def identity():
 source=json.loads((ROOT/'SOURCE.json').read_text())
 for name,expected in source['files'].items():
  if db.sha((ROOT/name).read_bytes())!=expected:raise ValueError('OCR 组件校验失败：'+name)
 java=shutil.which(os.environ.get('EVAL_JAVA', source.get('java','java')))
 if not java:raise ValueError('未找到 Java，请安装 JDK 17+ 或设置 EVAL_JAVA')
 source['java']=java
 return {**source,'adapter_sha256':db.sha(Path(__file__).read_bytes())}

def read(path):
 source=identity();java=Path(source['java'])
 cp=':'.join(str(p) for p in [ROOT/'ppocr.jar',*sorted((ROOT/'lib').glob('*.jar'))])
 try:r=subprocess.run([str(java),'-cp',cp,'MainKt',str(ROOT/'models'),str(Path(path).resolve())],capture_output=True,text=True,timeout=90)
 except subprocess.TimeoutExpired:raise ValueError('本机 OCR 超时；未切换其他引擎') from None
 if r.returncode:raise ValueError('本机 PP-OCR 执行失败；未自动回退 ML Kit')
 records=[];meta=None
 for line in r.stdout.splitlines():
  cols=line.split('\t')
  if cols[0]=='META':meta=list(map(int,cols[1:]))
  if cols[0]=='LINE':records.append({'text':base64.b64decode(cols[3]).decode(),'bounds':list(map(int,cols[1].split(','))),'score':float(cols[2])})
 if not meta:raise ValueError('OCR 未返回图像信息')
 w,h,ms=meta
 if any(not(0<=v['bounds'][0]<v['bounds'][2]<=w and 0<=v['bounds'][1]<v['bounds'][3]<=h) for v in records):raise ValueError('OCR 坐标越界')
 return {'ok':True,'engine':'ppocr_v6_tiny','engine_version':'v6_tiny','records':records,'width':w,'height':h,'duration_ms':ms,'image_sha256':db.sha(Path(path).read_bytes()),'backend_commit':source['backend_commit'],'execution':'local_offline_no_android_fallback'}
