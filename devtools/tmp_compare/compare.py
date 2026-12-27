import hashlib, sys, marshal
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader
import pefile
A, B = Path(sys.argv[1]), Path(sys.argv[2])
h = lambda b: hashlib.sha256(b).hexdigest()
def tree(p): return {f.relative_to(p).as_posix(): h(f.read_bytes()) for f in p.rglob('*') if f.is_file()}
a, b = tree(A), tree(B)
print('files', len(a), len(b), 'identical', sum(a[k] == b.get(k) for k in a))
print('only A', sorted(a.keys()-b.keys())); print('only B', sorted(b.keys()-a.keys()))
for k in sorted(a.keys() & b.keys()):
    if a[k] != b[k]: print('DIFF', k, (A/k).stat().st_size, (B/k).stat().st_size)
if len(sys.argv) > 3: sys.exit()
def exe(p):
    f = p/'FoxAir_Updater.exe'; r = CArchiveReader(str(f)); out = {}
    for n in r.toc:
        if n.endswith('.pyz'):
            z = r.open_embedded_archive(n)
            for m in z.toc:
                try: d = z.extract(m, raw=True)
                except TypeError: d = z.extract(m); d = marshal.dumps(d) if d is not None else b''
                out['pyz:'+m] = h(d or b'')
        else: out['pkg:'+n] = h(r.extract(n))
    pe = pefile.PE(str(f)); s = {x.Name.rstrip(b'\0').decode(): x.get_hash_sha256() for x in pe.sections}
    print(f, 'exe sha256', h(f.read_bytes()), 'overlay', pe.get_overlay_data_start_offset(), 'stamp', pe.FILE_HEADER.TimeDateStamp)
    return out, s
(x, s), (y, t) = exe(A), exe(B)
print('sections differing', [k for k in s if s[k] != t.get(k)], 'of', list(s))
print('embedded', len(x), len(y), 'only A', sorted(x.keys()-y.keys()), 'only B', sorted(y.keys()-x.keys()))
print('embedded DIFF', [k for k in x if k in y and x[k] != y[k]])
