"""Install hash-verified OCR assets; never downloads task data or credentials."""
from pathlib import Path
import hashlib,json,shutil,urllib.request
ROOT=Path(__file__).resolve().parent/'ocr_runtime'
SOURCE=json.loads((ROOT/'SOURCE.json').read_text())
MAVEN='https://repo.maven.apache.org/maven2/'
ARTIFACTS={
 'lib/onnxruntime-1.20.0.jar':MAVEN+'com/microsoft/onnxruntime/onnxruntime/1.20.0/onnxruntime-1.20.0.jar',
 'lib/kotlin-stdlib-2.0.20.jar':MAVEN+'org/jetbrains/kotlin/kotlin-stdlib/2.0.20/kotlin-stdlib-2.0.20.jar',
}
def valid(path,expected):
 return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==expected

def main():
 for name,expected in SOURCE['files'].items():
  path=ROOT/name
  if valid(path,expected):continue
  if name.startswith('models/'):
   source=ROOT.parents[1]/'app/src/main/assets/ppocr'/path.name
   if not valid(source,expected):raise RuntimeError('DP OCR asset differs from pinned version: '+name)
   path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,path)
  elif name in ARTIFACTS:
   path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.download')
   try:
    with urllib.request.urlopen(ARTIFACTS[name],timeout=120) as response,tmp.open('wb') as out:shutil.copyfileobj(response,out)
    if not valid(tmp,expected):raise RuntimeError('Checksum mismatch: '+name)
    tmp.replace(path)
   finally:tmp.unlink(missing_ok=True)
  else:raise RuntimeError('Tracked OCR source differs: '+name)
 print('OCR assets verified. Install JDK 17+ and set EVAL_JAVA if java is not on PATH.')
if __name__=='__main__':main()
