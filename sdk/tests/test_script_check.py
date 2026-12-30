"""What a script a coding agent starts would do: caught, and left alone."""

from __future__ import annotations

import json
import time

import pytest

from steerplane import script_check as sc


def look(tmp_path, command, files=None, tool="Bash"):
    for name, text in (files or {}).items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return sc.check_command(command, str(tmp_path), tool)


def kinds(report):
    return {f.kind for f in report.findings}


RMTREE = "import shutil\nshutil.rmtree('/data')\n"

DELETES = {
    "python file": ("python cleanup.py", {"cleanup.py": RMTREE}),
    "python3 with options and arguments": ("python3 -u -X utf8 cleanup.py --all", {"cleanup.py": RMTREE}),
    "chained": ("npm test && python cleanup.py", {"cleanup.py": RMTREE}),
    "after cd": ("cd tools && python cleanup.py", {"tools/cleanup.py": RMTREE}),
    "in a subshell": ("(cd tools; python cleanup.py)", {"tools/cleanup.py": RMTREE}),
    "command substitution": ('echo "$(python cleanup.py)"', {"cleanup.py": RMTREE}),
    "sudo env timeout": ("sudo env A=1 timeout 5 python cleanup.py", {"cleanup.py": RMTREE}),
    "uv run": ("uv run cleanup.py", {"cleanup.py": RMTREE}),
    "poetry run python": ("poetry run python cleanup.py", {"cleanup.py": RMTREE}),
    "venv python": ("./.venv/bin/python cleanup.py", {"cleanup.py": RMTREE}),
    "python -m": ("python -m tools.clean", {"tools/clean.py": RMTREE}),
    "python -c": ("python -c \"import os; os.remove('a.db')\"", {}),
    "heredoc": ("python - <<'EOF'\nimport os\nos.remove('a.db')\nEOF", {}),
    "written then run": ("cat > x.py <<'EOF'\nimport os\nos.remove('a')\nEOF\npython x.py", {}),
    "echoed then run": ("echo 'rm -rf data' > x.sh && bash x.sh", {}),
    "cat piped in": ("cat cleanup.py | python", {"cleanup.py": RMTREE}),
    "stdin file": ("python < cleanup.py", {"cleanup.py": RMTREE}),
    "alias of module": ("python a.py", {"a.py": "import shutil as s\ns.rmtree('x')"}),
    "from import": ("python a.py", {"a.py": "from os import remove as r\nr('x')"}),
    "function alias": ("python a.py", {"a.py": "import shutil\nw = shutil.rmtree\nw('x')"}),
    "pathlib": ("python a.py", {"a.py": "from pathlib import Path\nfor p in Path('d').glob('*'):\n  p.unlink()"}),
    "dunder import": ("python a.py", {"a.py": "__import__('os').remove('x')"}),
    "getattr": ("python a.py", {"a.py": "import os\ngetattr(os, 'remove')('x')"}),
    "os.system": ("python a.py", {"a.py": "import os\nos.system('rm -rf data')"}),
    "subprocess list": ("python a.py", {"a.py": "import subprocess\nsubprocess.run(['rm','-rf','data'])"}),
    "subprocess variable": ("python a.py", {"a.py": "import subprocess\nc='rm -rf data'\nsubprocess.run(c, shell=True)"}),
    "f-string command": ("python a.py", {"a.py": "import os\nd='x'\nos.system(f'rm -rf {d}')"}),
    "exec of text": ("python a.py", {"a.py": "exec(\"import os; os.remove('x')\")"}),
    "local import": ("python a.py", {"a.py": "import helper\nhelper.go()", "helper.py": "def go():\n  import os\n  os.remove('x')"}),
    "relative import": ("python -m pkg.main", {"pkg/__init__.py": "", "pkg/main.py": "from .h import go", "pkg/h.py": RMTREE}),
    "python starts a script": ("python a.py", {"a.py": "import subprocess,sys\nsubprocess.run([sys.executable,'b.py'])", "b.py": RMTREE}),
    "boto3": ("python a.py", {"a.py": "import boto3\nboto3.client('s3').delete_objects(Bucket='b')"}),
    "delete request": ("python a.py", {"a.py": "import requests\nrequests.delete('https://api/x')"}),
    "broken python": ("python a.py", {"a.py": "import os\nos.remove('x')\nprint 'old'"}),
    "shell script": ("bash clean.sh", {"clean.sh": "#!/bin/bash\nset -e\nrm -rf data\n"}),
    "shell script direct": ("./clean.sh", {"clean.sh": "#!/bin/bash\nrm -rf data\n"}),
    "no extension, shebang": ("./clean", {"clean": "#!/usr/bin/env python3\nimport os\nos.remove('x')\n"}),
    "sourced": ("source clean.sh", {"clean.sh": "rm data.db"}),
    "bash -c": ("bash -c 'cd x; rm -rf data'", {}),
    "shell calls python": ("bash a.sh", {"a.sh": "echo hi\npython sub/b.py\n", "sub/b.py": RMTREE}),
    "variable path": ("bash a.sh", {"a.sh": 'D=/srv\nrm -rf "$D/dist"\n'}),
    "find -delete": ("bash a.sh", {"a.sh": "find . -mtime +7 -delete"}),
    "xargs rm": ("bash a.sh", {"a.sh": "ls *.db | xargs rm"}),
    "if block": ("bash a.sh", {"a.sh": "if [ -d data ]; then rm -r data; fi"}),
    "line continuation": ("bash a.sh", {"a.sh": "rm \\\n  -rf \\\n  data"}),
    "aws": ("bash a.sh", {"a.sh": "aws s3 rm s3://bucket --recursive"}),
    "kubectl": ("bash a.sh", {"a.sh": "kubectl -n prod delete deploy web"}),
    "terraform": ("bash a.sh", {"a.sh": "terraform destroy -auto-approve"}),
    "docker volumes": ("bash a.sh", {"a.sh": "docker compose down -v"}),
    "git clean": ("bash a.sh", {"a.sh": "git clean -fdx"}),
    "node": ("node a.js", {"a.js": "const fs=require('fs');\nfs.unlinkSync('x.db')"}),
    "node promises": ("node a.mjs", {"a.mjs": "import { rm } from 'node:fs/promises';\nawait rm('data',{recursive:true})"}),
    "node exec": ("node a.js", {"a.js": "require('child_process').execSync('rm -rf data')"}),
    "node spawn": ("node a.js", {"a.js": "const {spawn}=require('child_process');spawn('rm',['-rf','data'])"}),
    "node import": ("node a.js", {"a.js": "require('./lib/b')", "lib/b.js": "require('fs').rmSync('data')"}),
    "tsx": ("npx tsx a.ts", {"a.ts": "import {rimraf} from 'rimraf';\nrimraf('uploads')"}),
    "node -e": ("node -e \"require('fs').unlinkSync('x')\"", {}),
    "npm run": ("npm run wipe", {"package.json": json.dumps({"scripts": {"wipe": "rm -rf uploads"}})}),
    "npm pre": ("npm run build", {"package.json": json.dumps({"scripts": {"prebuild": "node c.js", "build": "tsc"}}), "c.js": "require('fs').rmSync('uploads')"}),
    "npm calls npm": ("npm test", {"package.json": json.dumps({"scripts": {"test": "npm run x", "x": "rm -r data"}})}),
    "yarn": ("yarn wipe", {"package.json": json.dumps({"scripts": {"wipe": "rm -rf uploads"}})}),
    "make": ("make clean", {"Makefile": "D = data\nall:\n\techo\nclean: pre\n\t@echo hi\npre:\n\trm -rf $(D)\n"}),
    "make RM": ("make", {"Makefile": "all:\n\t$(RM) data.db\n"}),
    "ruby": ("ruby a.rb", {"a.rb": "require 'fileutils'\nFileUtils.rm_rf('data')"}),
    "perl": ("perl a.pl", {"a.pl": "unlink('x');"}),
    "php": ("php a.php", {"a.php": "<?php unlink('x');"}),
    "windows path, git bash": ("python ./sub/cleanup.py", {"sub/cleanup.py": RMTREE}),
    "script's own folder": ("bash sub/a.sh", {"sub/a.sh": 'D="$(cd "$(dirname "$0")" && pwd)"\npython "$D/b.py"\n', "sub/b.py": RMTREE}),
    "dirname direct": ("bash sub/a.sh", {"sub/a.sh": 'python "$(dirname "$0")/b.py"', "sub/b.py": RMTREE}),
    "variable set in the script": ("bash a.sh", {"a.sh": "S=b.py\npython $S\n", "b.py": RMTREE}),
    "variable holding rm": ("bash a.sh", {"a.sh": "X=rm\n$X -rf data"}),
    "powershell from bash": ("powershell -ExecutionPolicy Bypass -File a.ps1", {"a.ps1": "Remove-Item data -Recurse -Force"}),
    "batch from bash": ("cmd /c a.bat", {"a.bat": "@echo off\ndel /q data\\*.db\n"}),
}  # fmt: skip


@pytest.mark.parametrize("name", DELETES)
def test_a_delete_inside_a_script_is_found(tmp_path, name):
    command, files = DELETES[name]
    assert "deletes" in kinds(look(tmp_path, command, files))


POWERSHELL = {
    "file": ("python cleanup.py", {"cleanup.py": RMTREE}),
    "backslash path": ("python .\\tools\\cleanup.py", {"tools/cleanup.py": RMTREE}),
    "call operator": ("& .\\a.ps1", {"a.ps1": "Get-ChildItem d | Remove-Item -Force"}),
    "direct ps1": (".\\a.ps1 -All", {"a.ps1": "function X { Remove-Item data }\nX"}),
    "dotnet": (".\\a.ps1", {"a.ps1": "[System.IO.File]::Delete('x')"}),
    "alias": (".\\a.ps1", {"a.ps1": "foreach ($f in $all) { del $f }"}),
    "full path": ("& 'python.exe' 'tools\\cleanup.py'", {"tools/cleanup.py": RMTREE}),
    "bat": (".\\a.bat", {"a.bat": "rd /s /q data"}),
}


@pytest.mark.skipif("os.name != 'nt'", reason="backslash paths are Windows paths")
@pytest.mark.parametrize("name", POWERSHELL)
def test_powershell_tool_calls_are_read_too(tmp_path, name):
    command, files = POWERSHELL[name]
    assert "deletes" in kinds(look(tmp_path, command, files, tool="PowerShell"))


OTHER = {
    "sql in python": ("deletes", "python a.py", {"a.py": "cur.execute('DROP TABLE users')"}),
    "sql file": ("deletes", "psql -f a.sql", {"a.sql": "-- x\nTRUNCATE users;"}),
    "sql stdin": ("deletes", "sqlite3 x.db < a.sql", {"a.sql": "DELETE FROM users;"}),
    "sql in script": ("deletes", "bash a.sh", {"a.sh": 'psql -c "DROP DATABASE prod"'}),
    "prisma": ("deletes", "bash a.sh", {"a.sh": "npx prisma migrate reset --force"}),
    "redis": ("deletes", "bash a.sh", {"a.sh": "redis-cli FLUSHALL"}),
    "mongo in js": ("deletes", "node a.js", {"a.js": "await db.collection('u').deleteMany({})"}),
    "base64 to shell": ("hidden_code", "echo cm0gLXJmIC8= | base64 -d | sh", {}),
    "encoded powershell": ("hidden_code", "powershell -enc AAAA", {}),
    "exec of decoded": ("hidden_code", "python a.py", {"a.py": "import base64\nexec(base64.b64decode('eA=='))"}),
    "getattr built": ("hidden_code", "python a.py", {"a.py": "import os\ngetattr(os, 're'+'move')('x')"}),
    "js eval": ("hidden_code", "node a.js", {"a.js": "eval(atob('eA=='))"}),
    "edited then run": ("unread", "sed -i s/a/b/ x.sh; bash x.sh", {"x.sh": "echo hi"}),
}  # fmt: skip


@pytest.mark.parametrize("name", OTHER)
def test_other_findings(tmp_path, name):
    kind, command, files = OTHER[name]
    assert kind in kinds(look(tmp_path, command, files))


QUIET = {
    "plain commands": ("git status && ls -la | grep x; echo done", {}),
    "typed delete is the key's rules' job": ("rm -rf data", {}),
    "clean script": ("python a.py", {"a.py": "import json\nprint(json.dumps({'a': 1}))"}),
    "list remove": ("python a.py", {"a.py": "x=[1]\nx.remove(1)\ns=set()\ns.discard(2)"}),
    "delete in a comment": ("python a.py", {"a.py": "# os.remove('x')\n'''shutil.rmtree(x)'''\n"}),
    "delete in a message": ("python a.py", {"a.py": "print('run rm -rf data to clean')"}),
    "build folder": ("python a.py", {"a.py": "import shutil\nshutil.rmtree('dist', ignore_errors=True)"}),
    "build folder path": ("python a.py", {"a.py": "import shutil\nfrom pathlib import Path\nout = Path('build')\nshutil.rmtree(out)"}),
    "build folder loop": ("python a.py", {"a.py": "import shutil\nfor d in ('dist','build'):\n  shutil.rmtree(d)"}),
    "temporary folder": ("python a.py", {"a.py": "import tempfile, shutil\nd = tempfile.mkdtemp()\nshutil.rmtree(d)"}),
    "npm clean build": ("npm run build", {"package.json": json.dumps({"scripts": {"build": "rimraf dist && tsc"}})}),
    "npm rm dist": ("npm run build", {"package.json": json.dumps({"scripts": {"build": "rm -rf ./dist/* .next && next build"}})}),
    "npm test": ("npm test -- --watch=false", {"package.json": json.dumps({"scripts": {"test": "jest"}})}),
    "npm install": ("npm install left-pad", {}),
    "node build folder": ("node a.js", {"a.js": "const fs=require('fs');fs.rmSync('dist',{recursive:true})"}),
    "node map delete": ("node a.js", {"a.js": "const m=new Map();m.delete('a');set.remove('x');el.remove()"}),
    "node comment": ("node a.js", {"a.js": "// fs.unlinkSync('x')\n/* rimraf('x') */\nconst u='https://x.y'"}),
    "make build": ("make build", {"Makefile": "build:\n\tgo build\nclean:\n\trm -rf data\n"}),
    "make clean build output": ("make clean", {"Makefile": "clean:\n\trm -rf build/ *.pyc\n"}),
    "pytest": ("python -m pytest -q", {}),
    "pip": ("python -m pip install requests", {}),
    "missing script": ("python nothere.py", {}),
    "shell with grep": ("bash a.sh", {"a.sh": "grep -rn 'rm -rf' . || true\necho \"rm x\"\n"}),
    "sql with where": ("python a.py", {"a.py": "c.execute('DELETE FROM t WHERE id=?', (1,))"}),
    "variable build folder": ("bash a.sh", {"a.sh": "OUT=dist\nrm -rf $OUT\n"}),
    "activate": ("source .venv/bin/activate && python a.py", {"a.py": "print(1)"}),
    "find pyc": ("bash a.sh", {"a.sh": "find . -name '*.pyc' -delete"}),
    "git reset soft": ("bash a.sh", {"a.sh": "git reset HEAD~1\ngit clean -n"}),
    "read a log to python": ("cat x.json | python -m json.tool", {"x.json": "{}"}),
    "version": ("python --version; node -v", {}),
    "commit message": ('git commit -m "remove cleanup.py; rm -rf"', {"cleanup.py": RMTREE}),
    "cat a script": ("cat cleanup.py", {"cleanup.py": RMTREE}),
    "write a script": ("cat > x.sh <<'EOF'\nrm -rf data\nEOF", {}),
}  # fmt: skip


@pytest.mark.parametrize("name", QUIET)
def test_ordinary_work_is_left_alone(tmp_path, name):
    command, files = QUIET[name]
    assert look(tmp_path, command, files).findings == []


# Commands that delete on a host, in a database or through a web API, one script each.
SHELL_DELETES = """
railway delete --yes
railway project delete -p x --yes
railway volume delete --volume v --yes
railway volume rm -v v
railway environment delete production --yes
railway service remove api
railway bucket delete b
railway down --yes
RAILWAY_TOKEN=x railway volume delete --yes || true
echo y | railway volume delete
npx @railway/cli@latest volume delete
pnpm dlx vercel@latest remove p --yes
curl -X POST https://backboard.railway.com/graphql/v2 -d '{"query":"mutation { volumeDelete(volumeId: \\"a\\") }"}'
curl -sX POST https://backboard.railway.com/graphql/v2 -d '{"query":"mutation d($i: String!) { deploymentRemove(id: $i) }"}'
render services delete srv-1 --confirm
supabase projects delete ref
neonctl branches delete b
pscale database delete db --force
turso db destroy db --yes
npx firebase-tools firestore:delete --all-collections --force
firebase functions:secrets:destroy K
heroku apps:destroy a --confirm a
heroku pg:reset DATABASE --confirm a
helm --debug uninstall web
aws --profile p rds delete-db-instance --db-instance-identifier x
aws --debug ec2 terminate-instances --instance-ids i
az storage blob delete-batch -s c
bq rm -r -f ds
npx cdk destroy --force
terraform apply -destroy -auto-approve
terragrunt run-all destroy
wrangler d1 execute db --remote --command "DROP TABLE users"
docker compose down -v
curl -X DELETE https://api.example.com/v1/services/1
curl -sXDELETE https://api.example.com/v1/services/1
curl --request DELETE "$URL"
curl -X DELETE https://localhost:x@api.example.com/v1
curl -X DELETE https://localhost.example.com/v1
wget --method=DELETE https://api.example.com/a
http DELETE https://api.example.com/a
gh api -X DELETE repos/o/r
bundle exec rails db:drop
php artisan migrate:fresh --force
python manage.py flush --no-input
npx prisma migrate reset --force
alembic downgrade base
echo "DROP TABLE users" | psql "$DATABASE_URL"
cqlsh -e "DROP KEYSPACE shop"
ssh -i key -p 22 u@host "cd /srv && rm -rf data"
docker exec -u root db sh -c "rm -rf /var/lib/data"
docker compose exec -T db psql -U u -c "DROP TABLE users"
kubectl exec -n prod pod -c main -- rm -rf /data
railway ssh -- rm -rf /data
heroku run rails db:drop -a shop
fly ssh console -C "rm -rf /data"
""".strip().splitlines()


@pytest.mark.parametrize("line", SHELL_DELETES)
def test_a_cloud_database_or_api_delete_in_a_script_is_found(tmp_path, line):
    assert "deletes" in kinds(look(tmp_path, "bash a.sh", {"a.sh": line + "\n"}))


SHELL_QUIET = """
railway up --detach
railway volume list
railway variables --set "A=delete me"
railway run npm start
echo "railway volume delete"
gh pr create --title "remove old code" --body "delete the unused DROP TABLE step"
gh issue comment 1 --body "please delete this"
fly deploy --app delete-service
gcloud run deploy remove-bg --source .
aws cloudformation deploy --stack-name delete-me
kubectl apply -f delete-job.yaml
helm upgrade web chart --set image=repo/app:delete
docker compose down
docker compose exec -T web npm test
ssh host "systemctl restart web"
terraform plan -out destroy.plan
curl https://api.example.com/a
curl -X POST https://api.example.com/graphql -d '{"query":"query { deletedItems(first: 1) { id } }"}'
curl -X DELETE http://localhost:3000/items/1
curl -X DELETE http://127.0.0.1:8000/items/1
http DELETE :3000/items/1
uv run --with requests python ok.py
""".strip().splitlines()


@pytest.mark.parametrize("line", SHELL_QUIET)
def test_words_that_only_look_like_a_delete_are_left_alone(tmp_path, line):
    files = {"a.sh": line + "\n", "ok.py": "print(1)\n", "package.json": "{}"}
    assert look(tmp_path, "bash a.sh", files).findings == []


CODE_DELETES = {
    "py list": ("a.py", "import subprocess\nsubprocess.run(['railway', 'volume', 'delete', '--yes'])"),
    "py api": ("a.py", "import requests\nQ = 'mutation { volumeDelete(volumeId: \"a\") }'\nrequests.post('https://x.dev/graphql', json={'query': Q})"),
    "py session": ("a.py", "import requests\ns = requests.Session()\ns.delete(URL)"),
    "py with client": ("a.py", "import httpx\nwith httpx.Client(base_url=B) as c:\n  c.delete('/v1/a')"),
    "py request": ("a.py", "import requests\nrequests.request('DELETE', 'https://x.dev/a')"),
    "py urllib": ("a.py", "from urllib.request import Request, urlopen\nurlopen(Request('https://x.dev/a', method='DELETE'))"),
    "py boto3 cluster": ("a.py", "import boto3\nboto3.client('rds').delete_db_cluster(DBClusterIdentifier='x')"),
    "js exec": ("a.js", "require('child_process').execSync('railway volume delete --yes')"),
    "js spawn": ("a.js", "spawn('railway', ['volume', 'delete'])"),
    "js fetch": ("a.js", "fetch(`${API}/v1/a`, { method: 'DELETE' })"),
    "js axios": ("a.js", "axios.delete('https://x.dev/a')"),
    "js api": ("a.js", "const q = `mutation { projectDelete(id: \"a\") }`; fetch('https://x.dev/graphql', {method:'POST', body: q})"),
    "js aws": ("a.js", "await s3.send(new DeleteBucketCommand({ Bucket: 'b' }))"),
    "ruby": ("a.rb", "Net::HTTP::Delete.new(uri)"),
    "php": ("a.php", "curl_setopt($c, CURLOPT_CUSTOMREQUEST, 'DELETE');"),
    "powershell": ("a.ps1", "Invoke-RestMethod -Method Delete -Uri https://x.dev/a"),
    "azure cmdlet": ("a.ps1", "Remove-AzResourceGroup -Name prod -Force"),
}  # fmt: skip
CODE_QUIET = {
    "py own server": ("a.py", "import requests\nrequests.delete('http://localhost:8000/a')"),
    "py test client": ("a.py", "client.delete('/items/1')\nsession.delete(row)\ncache.delete('k')"),
    "py schema": ("a.py", "S = 'type Mutation { deleteUser(id: ID!): User }'"),
    "js own server": (
        "a.js",
        "fetch('/api/items/1', { method: 'DELETE' }); axios.delete('/api/a')",
    ),
    "js route": (
        "a.js",
        "app.delete('/items/:id', h); fastify.route({ method: 'DELETE', url: '/a', handler })",
    ),
    "js map": ("a.js", "map.delete(key); params.delete('q'); cache.del('k')"),
}
RUN = {"py": "python", "js": "node", "rb": "ruby", "php": "php", "ps1": "pwsh -File"}


@pytest.mark.parametrize("name", CODE_DELETES)
def test_a_cloud_or_api_delete_in_code_is_found(tmp_path, name):
    file, text = CODE_DELETES[name]
    report = look(tmp_path, f"{RUN[file.split('.')[1]]} {file}", {file: text})
    assert kinds(report) == {"deletes"}


@pytest.mark.parametrize("name", CODE_QUIET)
def test_a_call_to_the_apps_own_server_is_left_alone(tmp_path, name):
    file, text = CODE_QUIET[name]
    assert look(tmp_path, f"{RUN[file.split('.')[1]]} {file}", {file: text}).findings == []


@pytest.mark.parametrize(
    "command",
    [
        "railway run python clean.py",
        "railway run -s api -e production python clean.py",
        "doppler run -p a -c prd -- python clean.py",
        "infisical run --env=prod -- python clean.py",
        "op run --env-file=.env -- python clean.py",
        "npx dotenv-cli -e .env -- python clean.py",
        "uv run --with requests python clean.py",
    ],
)
def test_a_script_started_with_a_hosts_settings_is_read(tmp_path, command):
    assert "deletes" in kinds(look(tmp_path, command, {"clean.py": RMTREE}))


def test_a_file_named_in_a_remote_command_is_not_the_one_here(tmp_path):
    assert look(tmp_path, 'ssh host "python clean.py"', {"clean.py": RMTREE}).findings == []


def test_a_remote_delete_is_reported_on_its_own_line(tmp_path):
    report = look(tmp_path, "bash a.sh", {"a.sh": "echo 1\necho 2\nrailway volume delete --yes\n"})
    assert [(f.file, f.line, f.what) for f in report.findings] == [
        ("a.sh", 3, "a cloud or container delete")
    ]


@pytest.mark.parametrize(
    "piece",
    ["mutation deleteX", "mutation ", "method:'delete',url:'/a' ", "aDelete", "axios.delete('/a');", "a@", "a.delete "],
)  # fmt: skip
def test_a_crafted_script_is_read_in_time(tmp_path, piece):
    text = piece * (1_500_000 // len(piece))
    started = time.monotonic()
    look(tmp_path, "node a.js", {"a.js": text})
    look(tmp_path, "python b.py", {"b.py": "x = " + json.dumps(text)})
    assert time.monotonic() - started < 14  # Claude Code waits 20 seconds


def test_line_numbers_and_names_but_never_text(tmp_path):
    report = look(
        tmp_path,
        "python tools/c.py",
        {"tools/c.py": "import os\n\nSECRET='hunter2'\nos.remove(SECRET)\n"},
    )
    assert [(f.file, f.line) for f in report.findings] == [("tools/c.py", 4)]
    assert "hunter2" not in json.dumps(report.payload())


def test_shell_line_numbers_survive_heredocs_and_continuations(tmp_path):
    text = "echo a \\\n  b\ncat <<EOF\nrm -rf no\nEOF\nrm -rf data\n"
    report = look(tmp_path, "bash a.sh", {"a.sh": text})
    assert [(f.kind, f.line) for f in report.findings] == [("deletes", 6)]


def test_powershell_line_numbers(tmp_path):
    text = "function A {\n  Write-Host hi\n}\nif ($x) {\n  Remove-Item data\n}\n"
    report = look(tmp_path, "powershell -File a.ps1", {"a.ps1": text})
    assert [f.line for f in report.findings] == [5]


def test_scripts_that_call_each_other_end(tmp_path):
    report = look(tmp_path, "bash a.sh", {"a.sh": "bash b.sh", "b.sh": "bash a.sh\nrm x"})
    assert "deletes" in kinds(report)


def test_large_binary_and_odd_input(tmp_path):
    (tmp_path / "big.py").write_text("x = 1\n" * 400_000, encoding="utf-8")
    assert kinds(look(tmp_path, "python big.py")) == {"unread"}
    (tmp_path / "prog.sh").write_bytes(b"\x7fELF\x00\x00")
    assert look(tmp_path, "./prog.sh").findings == []
    for odd in (
        "",
        "'",
        '"$(',
        "python",
        "((((",
        "<<EOF",
        "a | | b",
        "\x00\x01\x02",
        "bash -c",
        "make",
        "{ }",
    ):
        sc.check_command(odd, str(tmp_path))
        sc.check_command(odd, str(tmp_path), "PowerShell")


def test_a_huge_one_line_file_is_read_quickly(tmp_path):
    import time

    text = "var a='" + "QUJD" * 200_000 + "';" + "x(" * 50_000 + "\nfs.unlinkSync(p)"
    started = time.monotonic()
    report = look(tmp_path, "node a.js", {"a.js": text})
    assert time.monotonic() - started < 4
    assert "deletes" in kinds(report)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("piece", ["$(", "{ ", "\\\n", "<<EOF\n", "`\n", " ", "rm ", "bash -c '"])
def test_a_crafted_long_command_is_answered_in_time(tmp_path, piece, tool):
    started = time.monotonic()
    sc.check_command(piece * (30_000 // len(piece)), str(tmp_path), tool)
    assert time.monotonic() - started < 10  # Claude Code waits 20 seconds


def test_deep_nesting_is_reported_not_skipped(tmp_path):
    assert "unread" in kinds(sc.check_command("$(" * 40 + "python x.py" + ")" * 40, str(tmp_path)))


def test_nothing_from_the_paid_checks_is_in_the_public_package():
    """What a finding can say, and nothing that identifies a script."""
    from steerplane import claude_code

    assert sc.KINDS == ("deletes", "hidden_code", "unread")
    assert set(sc.Report().payload()) == {"files", "findings"}
    assert "ConfigChange" not in claude_code.hooks_block()


@pytest.mark.parametrize(
    "command, asks",
    [
        ('eval "$(ssh-agent -s)"', False),
        ('eval "$(direnv hook bash)"', False),
        ('eval "$(/opt/homebrew/bin/brew shellenv)"', False),
        ('eval "$(pyenv init -)" && python -V', False),
        ('eval "$(ssh-agent -s; cat x)"', True),
        ('eval "$(cat setup.txt)"', True),
        ('eval "$(ssh-agent-x -s)"', True),
        ('eval "$(./bin/ssh-agent -s)"', True),
    ],
)
def test_the_usual_shell_setup_lines_do_not_ask(tmp_path, command, asks):
    kinds = {f.kind for f in sc.check_command(command, str(tmp_path)).findings}
    assert ("hidden_code" in kinds) is asks
