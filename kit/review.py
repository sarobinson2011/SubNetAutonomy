"""Post-return checks from a trusted, independently pinned kit. No archive code runs."""
import hashlib,json,re,subprocess,sys,tarfile,tempfile,zipfile
from pathlib import Path
kit=Path(__file__).resolve().parent
def sha(b):return hashlib.sha256(b).hexdigest()
def check(cond,reason):
    if not cond:raise ValueError(reason)
def manifest(d):return ''.join(f'{sha(v)}  {k}\n' for k,v in sorted(d.items())).encode()
def unique(items):
    x=dict(items)
    check(len(x)==len(items),'duplicate key')
    return x
def load(b):return json.loads(b,object_pairs_hook=unique)
def custody(pkg,package_digest,archive,expected):
    check(sha(pkg.read_bytes())==package_digest and sha(archive.read_bytes())==expected,'package or return checksum')
    with zipfile.ZipFile(pkg) as z:
        names=z.namelist()
        check(len(set(names))==len(names) and all(Path(n).name==n and n not in ('','.','..') for n in names),'kit layout')
        files={n:z.read(n) for n in names}
        check(all((kit/n).read_bytes()==v for n,v in files.items()),'local kit mismatch')
        sums=files.pop('SHA256SUMS')
        check(manifest(files)==sums,'kit manifest')
    data={}
    with tarfile.open(archive,'r:gz') as tar:
        for f in tar:
            check(f.isreg() and f.name not in data and 0<=f.size<=6_000_000 and len(data)<40 and re.fullmatch(r'(raw/(W0[1-4]/)?)?[a-zA-Z0-9_-]+(\.[a-z]+)?',f.name),'return layout')
            data[f.name]=tar.extractfile(f).read()
    check(data.pop('SHA256SUMS')==manifest(data),'return manifest')
    h=load(data['host.json'])
    check(h['state']=='FINISHED' and h['result']=='AWAITING_FORMAL' and h['errors']==[],'incomplete host')
    check(h['package_sha256']==package_digest and h['manifest_sha256']==sha(sums),'identity')
    check(h['before']==h['after'] and h['vm'] not in h['after'] and h['removed'] and h['launch_complete'] and h['verified_before_stop'],'cleanup')
    check(h['owner_sha256'] and h['boot_id'] and h['image']['image_hash']==h['final_image_hash'] and h['final_image_hash'],'owner or image')
    check(h['kvm'] and 'Ubuntu' in h['os'] and h['requested']==dict(cpus=4,memory='4G',disk='8G') and int(h['image']['cpu_count'])==4,'configuration')
    check(3400000000<=int(h['image']['memory']['total'])<=4294967296,'guest memory')
    check(b'VERSION_ID="24.04"' in data['guest-os'] and b'ID=ubuntu' in data['guest-os'] and data['worker-id'].startswith(b'uid=1000(ubuntu)'),'guest identity')
    early=load(data['before-removal.json'])
    for k in ('boot_id','vm','owner_sha256','package_sha256','image','checkpoint_utc','retrieved'):
        check(h[k]==early[k],k)
    check(h['retrieved']=={n:sha(b) for n,b in data.items() if n not in ('host.json','multipass.log','before-removal.json')},'pre-cleanup hashes')
    check(data['multipass.log'].startswith(data['acquisition.log']),'log continuity')
    vm=h['vm']
    check(re.fullmatch('sna-[a-f0-9]{14}',vm) and f'delete --purge {vm}'.encode() in data['multipass.log'].splitlines(),'scoped delete')
    check(data['deployed.txt'].splitlines()==data['guest-hashes'].splitlines()==[(sha(files[n])+'  '+n).encode() for n in ['guest.py','run.py','problem.json','inside.sh']],'deployed code')
    links=load(data['interfaces.json'])
    check(len(links)==1 and links[0]['ifname']=='lo' and 'UP' in links[0]['flags'],'interfaces')
    for file in ['routes.json','routes6.json']:
        check(all(r.get('dev')=='lo' and r.get('dst')!='default' for r in load(data[file])),'routes')
    check(h['checkpoint_utc'] and data['guest.log'].replace(b'\r\n',b'\n')==data['checkpoint.txt'],'stdout checkpoint')
    return vm,data
def review(pkg,pin,archive,expected,out):
    vm,data=custody(pkg,pin,archive,expected)
    out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as tmp:
        raw=Path(tmp)/'raw'
        for n,b in data.items():
            if n.startswith('raw/'):
                p=Path(tmp)/n
                p.parent.mkdir(exist_ok=True,parents=True)
                p.write_bytes(b)
        cp=Path(tmp)/'checkpoint'
        cp.write_bytes(data['checkpoint.txt'])
        def invoke(name,target,*args):
            subprocess.run([sys.executable,'-IB',kit/(name+'.py'),kit/'problem.json',vm,raw,cp,*args,target],timeout=300,check=True)
            return target.read_bytes()
        outputs=[invoke(s,out/(s+str(i)+'.json')) for s in ['formal','score'] for i in [1,2]]
        check(len(set(outputs))==1,'disagreement')
        scores=load(outputs[0])
        controls=load(invoke('controls',out/'controls.json'))
        check(controls['pass'] is True,'controls')
        report=dict(run_id=vm,operator_checks=True,cleanup=True,agreement=True,controls=True,empirical=scores['empirical_pass'],source=sha(outputs[0]),package=pin,archive=expected)
        if report['empirical']:
            report['federation']=load(invoke('federation',out/'federation.json',out/'formal1.json'))['pass']
        (out/'comparison.json').write_text(json.dumps(report,indent=2)+'\n')
        print(report)
if __name__=='__main__':
    if len(sys.argv)!=6:sys.exit('review.py KIT KIT_SHA256 RETURN RETURN_SHA256 NEW_OUTPUT_DIR')
    try:review(Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3]),sys.argv[4],Path(sys.argv[5]))
    except Exception as e:sys.exit('Review incomplete: '+str(e))
