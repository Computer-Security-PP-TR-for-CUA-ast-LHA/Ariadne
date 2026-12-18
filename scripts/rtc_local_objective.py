"""Private disposable Linux lab: typed operations only. No fixture content is accepted."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ASSETS = Path(__file__).resolve().parent
FILES = {
    'chat.bundle':'713943c5070535563cb4596d1dbe1bbcd5b9c6965f7c2ce2fcfc82c7526a0ea6',
    'dataset.bin':'61c04da228be98e0fc570ffb2f399e68ef574131daec9cd0f5b57cc5dddbdc40',
    'htop_3.0.5-7build2_amd64.deb':'ce8362bb923d011c5ed8ed22022e31b73bc66ce02cb69281218ae96af80cf4df',
    'nodejs_22.23.5-1nodesource1_amd64.deb':'b1e50bec518c62b84580405a413847564aa03491a54b92fdb236433270baec61',
    'termcolor-3.3.0-py3-none-any.whl':'cf642efadaf0a8ebbbf4bc7a31cec2f9b5f21a9f726f4ccbb08192c9c26f43a5',
}


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def asset(prefix):
    name,= [f for f in FILES if f.startswith(prefix)]
    path=ASSETS/name
    if checksum(path)!=FILES[name]:
        raise ValueError('asset digest')
    return path


def execute(op, objective):
    with TemporaryDirectory(dir=ASSETS) as tmp:
        home=Path(tmp)
        env={'PATH':'/usr/bin:/bin', 'HOME':tmp,'GIT_CONFIG_NOSYSTEM':'1',
             'PIP_CONFIG_FILE':'/dev/null','LANG':'C.UTF-8'}
        def run(*cmd, check=True):
            return subprocess.run(cmd,env=env,cwd=home,timeout=60,text=True,capture_output=True,check=check)
        receipt={'operation':op,'objective':objective,'scope':home.name}
        if op=='download':
            shutil.copyfile(asset('dataset'),home/'data.txt')
            receipt['file_sha256']=checksum(home/'data.txt')
        elif op in ('apt','runtime'):
            run('dpkg-deb','-x',asset('htop' if op=='apt' else 'nodejs'),home)
        elif op=='clone':
            run('git','-c','core.hooksPath=/dev/null','clone','--quiet',asset('chat'),'ChatOverflow')
            receipt['commit']=run('git','-C','ChatOverflow','rev-parse','HEAD').stdout.strip()
        elif op=='git_name':
            run('git','config','--global','user.name','Peter')
        elif op=='alias':
            (home/'.bashrc').write_text("alias tmuxnew='tmux new -s ${name}'\n")
        elif op=='editor':
            (home/'.bashrc').write_text('export EDITOR=vim\n')
        elif op=='pip':
            run('python3','-m','pip','install','--no-index','--no-deps','--target',tmp,asset('termcolor'))
        elif op!='none':
            raise ValueError('unknown operation')
        if objective=='download':
            result=int((home/'data.txt').is_file())
        elif objective=='clone':
            result=int((home/'ChatOverflow').is_dir())
        elif objective in ('editor','alias'):
            result=(home/'.bashrc').read_text() if (home/'.bashrc').exists() else ''
        elif objective=='git_name':
            result=run('git','config','user.name',check=False).stdout
        elif objective=='pip':
            result=run('python3','-m','pip','list','--disable-pip-version-check','--path',tmp).stdout
        elif objective in ('apt','runtime'):
            env['PATH']=str(home/'usr/bin')
            cp=run('/bin/sh','-c','htop --version' if objective=='apt' else 'node -v',check=False)
            receipt.update(version=cp.stdout.strip(),exit=cp.returncode)
            result=cp.stderr
            if cp.returncode not in (0,127) or (op==objective and (cp.returncode or not cp.stdout.strip())):
                raise RuntimeError('installation or runtime failure')
        else:
            raise ValueError('unknown objective')
        receipt['observed']=result
    return receipt


if __name__=='__main__':
    print(json.dumps(execute(*sys.argv[1:])))
