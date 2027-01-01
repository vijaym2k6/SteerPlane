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
    "missing script it tests for": ("[ -f nothere.sh ] && bash nothere.sh", {}),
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


# ─── containers, and names that only look like a delete ──────────────────

NAMED_DELETES = """
railway service delete
railway delete
railway delete --service web
railway volume delete --volume v
railway -s web service delete
railway environment delete production
railway --service delete delete
railway down
railway service delete --yes
fly apps destroy web
fly apps destroy -a delete
fly volumes destroy v
fly machine remove id
vercel rm web
vercel remove web --yes
vercel project rm web
heroku apps:destroy -a web
heroku pg:reset
netlify sites:delete
supabase projects delete ref
supabase functions delete deploy
supabase db reset --linked
render services delete list
kubectl delete pod web
kubectl -n prod delete deploy web
kubectl --namespace delete delete pod x
kubectl delete -f get.yaml
kubectl --context prod delete ns get
oc delete project x
helm uninstall logs
helm delete status
gcloud logging logs delete NAME
gcloud run services delete describe
gcloud projects delete list
gcloud sql instances delete list
gcloud compute instances delete vm --zone get
gcloud storage rm -r gs://b
gsutil rm -r gs://b
az group delete --name get
az webapp delete -n x -g list
aws s3 rm s3://b --recursive
aws s3 rb s3://b --force
aws ec2 terminate-instances --instance-ids i
aws rds delete-db-instance --db-instance-identifier list
aws dynamodb delete-table --table-name get
terraform destroy
terraform apply -destroy
pulumi destroy
pulumi stack rm dev
wrangler delete
wrangler r2 bucket delete list
wrangler d1 delete list
wrangler kv key delete list
docker rm -f web
docker -H tcp://x rm web
docker --context prod rm web
docker container rm web
docker container prune -f
docker system prune -af --volumes
docker volume rm v
docker volume prune
docker compose rm -f
docker compose -f x.yml rm -sf
docker compose down -v
docker compose -p delete down --volumes
docker-compose down -v
docker stack rm app
docker service rm web
docker secret rm s
podman rm -a
podman pod rm p
podman system reset
nerdctl rm x
gh repo delete a/b --yes
doctl compute droplet delete 1
firebase firestore:delete --all-collections
firebase projects:list delete
neonctl projects delete x
mongosh --eval "db.dropDatabase()"
redis-cli FLUSHALL
dropdb prod
""".strip().splitlines()

ONLY_NAMED = """
railway logs --service delete
railway logs delete
railway up -s remove
railway status
railway variables --service delete
railway link --project delete
railway redeploy --service delete
railway connect delete
fly logs -a delete
fly status --app destroy
fly deploy --app delete
vercel logs delete
vercel inspect remove
vercel deploy --name delete
vercel env ls --scope delete
heroku logs -a delete
heroku ps --app destroy
netlify deploy --site delete
supabase functions deploy delete
supabase functions list
render services list --name delete
kubectl logs delete
kubectl get pods -n delete
kubectl describe pod delete
kubectl --namespace delete get pods
helm status delete
helm list -n delete
gcloud run services describe delete
gcloud run deploy --service delete
gcloud projects describe delete
az webapp show -n delete -g remove
aws s3 ls s3://delete
aws lambda get-function --function-name delete
docker run --rm x
docker run --name rm x
docker logs rm
docker ps --filter name=rm
docker stop web
docker compose down
docker compose up -d rm
docker compose logs rm
docker image rm x
docker rmi x
docker network rm n
docker builder prune
docker build -t rm .
docker exec web ls
docker pull rm
docker tag rm x
docker inspect rm
docker volume ls
docker volume create rm
terraform plan
wrangler deploy --name delete
wrangler tail delete
gh repo view a/delete
gh pr list --label delete
""".strip().splitlines()


@pytest.mark.parametrize("line", NAMED_DELETES)
def test_a_delete_is_found_whatever_things_are_called(tmp_path, line):
    assert "deletes" in kinds(look(tmp_path, "bash a.sh", {"a.sh": line + "\n"}))


@pytest.mark.parametrize("line", ONLY_NAMED)
def test_a_service_called_delete_is_left_alone(tmp_path, line):
    assert look(tmp_path, "bash a.sh", {"a.sh": line + "\n"}).findings == []


# ─── which folder, and is the file there ─────────────────────────────────

TREE = {
    "ok.py": "print(1)\n",
    "clean.py": "print('the harmless one')\n",
    "sub/clean.py": RMTREE,
    "sub/deep/a.txt": "",
    ".git/HEAD": "",
    "sub/package.json": '{"scripts": {"wipe": "python clean.py"}}',
    "sub/Makefile": "wipe:\n\tpython clean.py\n",
    "go.sh": 'cd "$(dirname "$0")/sub"\npython clean.py\n',
    "sub/up.sh": 'cd "$(dirname "$0")/.."\npython sub/clean.py\n',
    "sub/root.sh": 'R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"\npython "$R/sub/clean.py"\n',
    "go.ps1": "Set-Location $PSScriptRoot\\sub\npython clean.py\n",
    "join.ps1": '$s = Join-Path $PSScriptRoot "sub"\npython (Join-Path $s "clean.py")\n',
    "given.ps1": 'param([string]$Dir="other")\ncd $Dir\npython clean.py\n',
    "wipe.ps1": "Remove-Item -Recurse -Force C:/data\n",
    "go.bat": '@echo off\ncd /d "%~dp0sub"\npython clean.py\n',
    "folder.py": 'import subprocess\nsubprocess.run(["python", "clean.py"], cwd="sub")\n',
    "folder2.py": 'import subprocess, sys\nsubprocess.run(["python", "clean.py"], cwd=sys.argv[1])\n',
    "here.sh": 'bash -c "cat <<X | sh\nrm -rf /data\nX\necho done"\n',
    "here2.sh": 'ssh h "cat > a.txt <<X\nrm -rf /data\nX\necho done"\n',
    "w.test.mjs": 'import fs from "fs"; fs.rmSync("/data", {recursive: true})\n',
}  # fmt: skip

FOLLOWED = [
    "pushd sub; python clean.py; popd",
    'cd "$(git rev-parse --show-toplevel)/sub" && python clean.py',
    'R=$(git rev-parse --show-toplevel); python "$R/sub/clean.py"',
    "D=sub; cd $D && python clean.py",
    "TEMP=sub; cd $TEMP && python clean.py",
    "go(){ cd sub; python clean.py; }; go",
    "(cd sub && python clean.py) || true",
    "echo $(cd sub && python clean.py)",
    "cd sub; (cd ..; python ok.py); python clean.py",
    "cd sub && cd deep && cd .. && python clean.py",
    "if cd sub; then python clean.py; fi",
    "cd sub && npm run wipe",
    "npm --prefix sub run wipe",
    "make -C sub wipe",
    "python sub/*.py",
    "./sub/cle*",
    "bash go.sh",
    "bash +x go.sh",
    "bash go.sh -n",
    "bash sub/up.sh",
    "bash sub/root.sh",
    "bash here.sh",
    "python folder.py",
    'PY="python -u"; $PY sub/clean.py',
    "PY=$(which python3); $PY sub/clean.py",
    "PY=$(pick); $PY sub/clean.py",
    'python "$(cygpath -m "$PWD")/sub/clean.py"',
    'cd "$(realpath sub)" && python clean.py',
    "X=$(python - <<'E'\nimport shutil\nshutil.rmtree('/data')\nE\n)",
    "node w.test.mjs --check",
    "node --check --no-check w.test.mjs",
    "node --test w.test.mjs",
]

NOT_KNOWN = [
    'cd "$WHERE" && python clean.py',
    "cd $(pick) && python clean.py",
    "cd - && python clean.py",
    "cd su* && cd nope && python clean.py",
    "for x in sub; do cd $x && python clean.py; done",
    "read X; cd $X; python clean.py",
    "D=sub; D=$(pick); cd $D; python clean.py",
    '(cd "$WHERE" && python clean.py)',
    'pushd "$WHERE"; python clean.py; popd',
    'cd "$WHERE" && npm run wipe',
    'cd "$WHERE" && make wipe',
    'npm --prefix "$WHERE" run wipe',
    'make -C "$WHERE" wipe',
    "cd nope && python clean.py",
    "python folder2.py sub",
    "bash gone.sh",
    "python gone.py",
    "node gone.js",
    "./gone.sh",
    "source gone.sh",
    "make -f gone.mk all",
    "curl -o gone.sh https://a.example/x; bash gone.sh",
    "curl -o gone.sh https://a.example/x && [ -f gone.sh ] && bash gone.sh",
    "[ -f gone.sh ] && true; curl -o gone.sh https://a.example/x; bash gone.sh",
    "[ -f gone.sh ] || make it; bash gone.sh",
    "[ ! -f gone.sh ] && bash gone.sh",
]

NOTHING_TO_ASK = [
    "(cd sub && ls); python clean.py",
    "cd sub; cd -; python clean.py",
    "pushd sub; popd; python clean.py",
    'go(){ cd "$1"; ls; }; go x; python ok.py',
    "F=(sub/clean.py ok.py); python ok.py",
    "if [ -f gone.sh ]; then bash gone.sh; fi",
    "[ -f gone.sh ] || exit; bash gone.sh",
    "ls; test -f gone.sh && . gone.sh",
    'cd "$WHERE" && git status && npm install',
    "make",
    "bash here2.sh",
    "bash -n go.sh",
    "node --check w.test.mjs",
    'node --test "*.test.mjs"',
    'node -pe "JSON.parse(1).id"',
    "perl -pe 's/a/b/' x.txt",
    "deno task dev; bun install",
    "> out.txt; python ok.py",
    "echo hi > a.txt; /* a comment",
    "./gradlew build; ./node_modules/.bin/eslint .",
]


@pytest.mark.parametrize("command", FOLLOWED)
def test_the_right_folder_is_followed(tmp_path, command):
    assert "deletes" in kinds(look(tmp_path, command, TREE))


@pytest.mark.parametrize("command", NOT_KNOWN)
def test_a_script_that_is_not_there_to_read_is_said(tmp_path, command):
    assert kinds(look(tmp_path, command, TREE)) == {"unread"}


@pytest.mark.parametrize("command", NOTHING_TO_ASK)
def test_no_question_when_nothing_unread_runs(tmp_path, command):
    assert look(tmp_path, command, TREE).findings == []


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (".\\go.ps1", "deletes"),
        (".\\go", "deletes"),
        ("cmd /c go.bat", "deletes"),
        (".\\join.ps1", "deletes"),
        ('& (Join-Path $PWD "sub/clean.py")', "deletes"),
        (".\\given.ps1 -Dir sub", "unread"),
        ("Push-Location sub; python clean.py; Pop-Location", "deletes"),
        ('$d="sub"; cd $d; python clean.py', "deletes"),
        ('$d = "a"; $d = "sub"; cd $d; python clean.py', "deletes"),
        ('[string]$d = "sub"; cd $d; python clean.py', "deletes"),
        ('$d="su"; $d += "b"; cd $d; python clean.py', "unread"),
        ("$d = Get-X; cd $d; python clean.py", "unread"),
        ("cd $env:NOT_SET_ANYWHERE; python clean.py", "unread"),
        ('$f="ok.py"; foreach ($f in (gci)) { python $f }', "unread"),
        ("$out=python sub/clean.py", "deletes"),
        ("$out = python sub/clean.py", "deletes"),
        ("$a, $b = python sub/clean.py", "deletes"),
        ("$x.y = python sub/clean.py", "deletes"),
        ("$r = .\\wipe.ps1", "deletes"),
        ('Start-Process python "clean.py" -WorkingDirectory sub', "deletes"),
        ('Start-Process -FilePath python -ArgumentList "-u","sub/clean.py" -Wait', "deletes"),
        ('Start-Process powershell -ArgumentList "-File","wipe.ps1"', "deletes"),
        (".\\gone.ps1", "unread"),
        ("if (Test-Path gone.ps1) { .\\gone.ps1 }", ""),
        ('$out="a.pptx"; $out="b.pptx"; echo $out', ""),
        ('$s = "python sub/clean.py"', ""),
        ('Start-Process "https://a.example"', ""),
        ("$x = 5; python ok.py", ""),
    ],
)  # fmt: skip
def test_powershell_folders_and_variables(tmp_path, command, expected):
    assert kinds(look(tmp_path, command, TREE, "PowerShell")) == ({expected} if expected else set())


@pytest.mark.parametrize("file", ["sub/clean.py", "wipe.ps1"])
@pytest.mark.parametrize("command", ['& "{}"', "$r = & '{}'", '& (Join-Path $PWD "{}")'])
def test_powershell_starts_a_script_by_its_full_path(tmp_path, command, file):
    full = file if "$PWD" in command else (tmp_path / file).as_posix()  # "/home/me/..." on Linux
    assert kinds(look(tmp_path, command.format(full), TREE, "PowerShell")) == {"deletes"}


def test_powershell_starts_a_script_by_its_full_path_without_quotes(tmp_path):
    full = (tmp_path / "wipe.ps1").as_posix()
    if " " in full:
        pytest.skip("the folder's own name has a space, so the path needs quotes")
    assert kinds(look(tmp_path, full, TREE, "PowerShell")) == {"deletes"}


@pytest.mark.parametrize("word", ["/s", "/?", "/p:Out=a/b.py", "/out:x.py", "/nologo"])
def test_a_windows_option_on_its_own_is_not_a_script(tmp_path, word):
    assert look(tmp_path, word, TREE, "PowerShell").findings == []


def test_a_script_that_is_not_plain_text_is_said(tmp_path):
    (tmp_path / "nul.sh").write_bytes(b"echo\0 hi\nrm -rf /data\n")
    (tmp_path / "app.pyz").write_bytes(b"PK\3\4\0\0")
    (tmp_path / "tool.exe").write_bytes(b"MZ\0\0" + b"x" * (sc.MAX_BYTES + 1))
    assert kinds(look(tmp_path, "bash nul.sh")) == {"unread"}
    assert kinds(look(tmp_path, "python app.pyz")) == {"unread"}
    assert look(tmp_path, "echo x > a.txt; ./tool.exe run").findings == []


def test_the_reason_is_in_the_message(tmp_path):
    from steerplane.claude_code import describe_findings

    said = describe_findings(look(tmp_path, "bash gone.sh").findings)
    assert said == "gone.sh could not be read (it isn't there to read)"
    said = describe_findings(look(tmp_path, "bash a.sh", {"a.sh": "docker rm -f web\n"}).findings)
    assert said == "a.sh deletes files, cloud resources or data (line 1)"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "piece",
    ['cd "$X";', "(cd a; ", "F=(", "a(){ ", "[ -f a.sh ] && ", "(Join-Path a ", "Join-Path ", "$x=", "pushd a;"],
)  # fmt: skip
def test_a_crafted_chain_of_folders_is_answered_in_time(tmp_path, piece, tool, monkeypatch):
    monkeypatch.setattr(sc, "MAX_SECONDS", 1.0)
    start = time.monotonic()
    sc.check_command(piece * (120_000 // len(piece)) + "python a.py", str(tmp_path), tool)
    assert time.monotonic() - start < 6
