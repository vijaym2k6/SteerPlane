"""
What counts as a delete, for tools and libraries nobody listed by name.

``script_check`` follows scripts; this file holds the general rules it asks. A new
command line tool says "delete", "destroy" or "drop" like the others do, so the words
are what is looked for, and the lists here are of programs where those words are harmless.
"""

from __future__ import annotations

import re

# Programs that only show, copy, check or build text and code. A script named after one of
# these is not started by it, and a "delete" among its words is just text.
READERS = frozenset(
    "echo printf print cat bat less more head tail tac nl wc grep egrep fgrep rg ag ack sed diff cmp comm "
    "colordiff delta sort uniq cut paste tr fold fmt column file stat ls dir ll tree du df ln cp mv scp sftp "
    "install rename chmod chown chgrp touch mkdir which whereis type man info help whatis apropos tldr date cal "
    "basename dirname realpath readlink md5sum sha1sum sha256sum shasum cksum strings xxd od hexdump jq yq "
    "tar zip unzip gzip gunzip bzip2 xz zstd 7z code cursor vim vi nvim nano emacs subl open xdg-open start "
    "idea notepad ruff black isort flake8 pylint mypy pyright bandit autopep8 yapf pyflakes vulture radon "
    "pre-commit eslint prettier biome oxlint tsc tslint stylelint jshint standard xo shellcheck shfmt bashate "
    "pytest py.test tox nox unittest jest vitest mocha ava tap playwright cypress karma jasmine c8 nyc esbuild "
    "webpack rollup vite vite-build parcel swc babel terser uglifyjs browserify tsup unbuild ncc pkg next nuxt "
    "astro gatsby remix svelte-kit ng vue-cli-service storybook typedoc jsdoc sphinx-build mkdocs pdoc pandoc "
    "javac kotlinc scalac rustc rustfmt gofmt goimports golangci-lint swiftc swiftlint clang-format gcc g++ "
    "clang cc luacheck rubocop phpcs phpstan php-cs-fixer psalm hadolint yamllint markdownlint sqlfluff sqlc "
    "pg_dump pg_dumpall mysqldump mongodump nuitka pyinstaller cython pipreqs cloc tokei scc ctags sha512sum "
    "log info warn warning error err die fail fatal msg say note notice success debug step title header banner "
    "heading section true false : [ [[ test expr let read export set unset local declare readonly alias "
    "for select case in esac function return exit break continue shift wait sleep kill pkill killall jobs fg bg disown complete compgen "
    "write-host write-output write-error write-warning write-verbose out-file set-content add-content "
    "get-content get-item get-childitem test-path select-string where-object where sort-object "
    "logger notify-send osacompile envsubst tput clear reset".split()
)

# Programs that take software, settings or saved sessions away: easy to put back.
MANAGERS = frozenset(
    "npm pnpm yarn bun corepack pip pip3 pipx uv poetry pdm hatch rye conda mamba micromamba pixi cargo gem "
    "bundle composer brew port apt apt-get aptitude dpkg dnf yum rpm zypper pacman yay paru apk snap flatpak "
    "choco scoop winget nix nix-env asdf mise nvm fnm volta n rustup sdk pyenv rbenv go helm-plugin opam cabal "
    "stack luarocks cpan cpanm vcpkg conan pod carthage mas krew "
    "ip ifconfig route iptables ip6tables nft ufw firewall-cmd tc nmcli networksetup update-alternatives "
    "systemctl service launchctl sysctl modprobe rmmod ssh-add ssh-keygen gpg keychain git-lfs husky lefthook "
    "tmux screen zellij claude codex gemini steerplane copilot-cli aider mvn gradle gradlew cmake ninja bazel "
    "flutter dart shadcn shadcn-ui changeset lerna-changelog cdktf-cli wp-env adb xcrun simctl "
    "export-ts dircolors stty bind defaults xattr setfacl semanage chkconfig rc-update".split()
)
QUIET_TOOLS = READERS | MANAGERS

_STRONG = r"(?:delete|destroy|purge|wipe|terminate|drop|deprovision|undefine|nuke|erase|obliterate|decommission)"
_VERB = re.compile(
    rf"(?![\w-]*[-_](?:status|policy|protection|logs?|history|preview|date|marker)$)(?:{_STRONG}(?:[-_][a-z][\w-]*)?|(?:[a-z]+[-_])+(?:delete|destroy|purge|wipe|deletion)(?:[-_][\w-]+)?|"
    r"rm|remove|rmi|rmp|rmr|del|uninstall|remove[-_](?!orphans)[a-z][\w-]*|"
    r"(?:Delete|Terminate|Destroy|Drop)(?:[A-Z]\w*)?|DELETE|mrm)"
)
_FLAG = re.compile(
    r"--(?:delete|destroy|purge|wipe|drop|nuke)(?:-(?:all|after|before|during|excluded|delay|"
    r"emptydir-data|database|tables?|data))?(?:=true)?|/delete",
    re.I,
)
# After these words comes something's name, not another verb.
_NAMES_FOLLOW = frozenset(
    "list ls get describe show inspect view status info select log logs open top tail events link deploy "
    "up start stop restart create connect new use run exec test add edit rename search find history rollout "
    "make can-i auth explain template lint install upgrade pull push clone checkout switch login print plan "
    "cp copy sync put validate watch build serve dev help query enable disable config cache plugin plugins extension "
    "extensions alias aliases completion".split()
)
_SWITCHES = re.compile(
    r"-[a-zA-Z]{1,3}|--(?:yes|force|debug|verbose|quiet|json|silent|non-interactive|no-\S+|interactive|"
    r"auto-approve|confirm|all|recursive|global|local|remote|prod|production)|--[\w-]+=.*"
)
# Programs whose own name says it.
_NAMED_DELETE = re.compile(
    r"(?:lv|vg|pv)remove|userdel|groupdel|deluser|delgroup|rmuser|dropuser|dropdb|wipefs|blkdiscard|"
    r"rmr|memcflush|lxc-destroy|(?:[\w.]+[-_])?(?:delete|destroy|wipe|purge|nuke|uninstall)(?:[-_][\w-]+)?(?:\.\w+)?"
)
_DATA_WORDS = re.compile(
    r"(?:^|[ :])(?:db|database|schema|metadata|data|dataset|migrate|ecto|doctrine:\w+)[ :.]"
    r"(?:drop|reset|clean|clear|wipe|fresh|purge)(?: |$)",
    re.I,
)
# What the words don't cover.
_OTHERS = (
    (("knex",), r"migrate:rollback\b.*--all", "a database wipe"),
    (("rails", "rake"), r"\bdb:(?:schema|structure):load\b", "a database wipe"),
    (("flask", "alembic"), r"\bdowngrade base\b", "a database wipe"),
    (("goose",), r"(?:^| )(?:reset|down-to 0)(?: |$)", "a database wipe"),
    (("pg_restore",), r"(?:^| )(?:--clean|-\w*c\w*)(?: |$)", "a database wipe"),
    (("mongorestore",), r"--drop\b", "a database wipe"),
    (("redis-cli", "valkey-cli", "keydb-cli"), r"(?i)^(?!(?:-\S+ (?:\S+ )?)*(?:h?m?set|h?m?get|publish|[lrs]\w+|keys|exists|type|ttl) )(?:.* )?(?:flushall|flushdb|del|unlink)(?: |$)", "a database wipe"),
    (("manage.py",), r"^(?:flush|reset_db|sqlflush)\b", "a database wipe"),
    (("hdfs", "hadoop"), r"(?:^| )-(?:rm|rmr|rmdir|expunge)(?: |$)", "a file delete"),
    (("robocopy",), r"(?i)^(?!.* /l(?: |$)).* /(?:mir|purge|move|mov)(?: |$)", "a file delete"),
    (("sync", "rclone"), r"(?:^| )(?:sync|move)(?: |$)", "a file delete"),
    (("rsync",), r"--remove-source-files\b", "a file delete"),
    (("svn",), r"^(?:delete|rm|remove|del) \S*://", "saved work"),
    (("borg",), r"(?:^| )prune(?: |$)", "a file delete"),
    (("etcdctl", "nats"), r"(?:^| )(?:del|purge|rm)(?: |$)", "a database wipe"),
    (("kubectl", "oc", "k"), r"^(?:.* )?(?:drain .*--delete-emptydir-data|replace .*--force)\b|--type[= ]json .*\"remove\"",
     "a cloud or container delete"),
    (("sgdisk", "gdisk"), r"(?:^| )(?:--zap|--zap-all|-[zZod])(?: |$)", "a disk wipe"),
    (("parted",), r"(?:^| )(?:rm|mklabel|mktable)(?: |$)", "a disk wipe"),
    (("mdadm",), r"--zero-superblock\b", "a disk wipe"),
    (("cryptsetup",), r"(?i)(?:^| )(?:luksErase|erase|luksFormat)(?: |$)", "a disk wipe"),
    (("hdparm",), r"--security-erase", "a disk wipe"),
    (("cipher",), r"(?i)(?:^| )/w", "a disk wipe"),
    (("vault",), r"\bsecrets disable\b", "a cloud or container delete"),
    (("npm",), r"^unpublish\b", "a cloud or container delete"),
    (("gio",), r"^trash\b", "a file delete"),
    (("gpg", "gpg2"), r"--delete-", "a file delete"),
    (("hg",), r"^(?:strip|purge)\b", "saved work"),
    (("surreal",), r"(?i)\bREMOVE (?:TABLE|DATABASE|NAMESPACE)\b", "a database wipe"),
    (("docker",), r"^swarm leave\b", "a cloud or container delete"),
    (("ansible",), r"\bstate=absent\b", "a delete command"),
    (("lftp",), r"\b(?:mrm|rm|glob rm|mirror .*--delete)\b", "a file delete"),
    (("fd", "fdfind"), r"(?:^| )(?:-x|-X|--exec|--exec-batch) (?:rm|unlink|shred)\b", "a file delete"),
)  # fmt: skip
_GIT = re.compile(
    r"^(?:.* )?push(?=.* (?:--delete|-d|--mirror|--prune|--force|-f|\+\S+|:\S+)(?: |$))|"
    r"^(?:.* )?branch(?=.* (?:-D|-Df|--delete --force|-d -f)(?: |$))|"
    r"^(?:.* )?stash (?:drop|clear)\b|^(?:.* )?update-ref -d\b|^(?:.* )?reflog (?:expire|delete)\b|"
    r"^(?:.* )?gc\b.*--prune=(?:now|all)|^(?:.* )?worktree remove .*(?:-f|--force)\b|"
    r"^(?:.* )?(?:checkout(?: \S+)?(?: --)?|restore(?: --worktree)?) (?:\.|:/|\*)$|"
    r"^(?:.* )?(?:filter-branch|filter-repo)\b"
)
_CMDLET = re.compile(r"(?:remove|clear|uninstall|dismount|reset)-[a-z]\w+", re.I)
_CMDLETS_FINE = frozenset(
    "remove-variable remove-module remove-pssession remove-job remove-event remove-typedata remove-alias "
    "remove-psbreakpoint remove-psdrive remove-cimsession remove-item remove-pssnapin remove-itemproperty "
    "clear-host clear-variable clear-history clear-item clear-content clear-itemproperty clear-dnsclientcache "
    "uninstall-module uninstall-package uninstall-script uninstall-psresource uninstall-windowsfeature "
    "remove-appxpackage remove-appxprovisionedpackage remove-netfirewallrule remove-netipaddress "
    "remove-netroute remove-printer remove-printerdriver remove-windowsfeature remove-smbmapping "
    "remove-formatdata remove-customtype reset-computermachinepassword remove-types".split()
)
# script_check knows these well: containers, web requests, find.
_OWN_RULES = frozenset("docker podman nerdctl docker-compose podman-compose find curl curlie wget http https xh "
                       "xhs iwr irm invoke-webrequest invoke-restmethod dbt".split())  # fmt: skip
_REHEARSAL = re.compile(
    r"--dry-?run(?:=(?:client|server|true|all|1))?|--help|--what-?if|-whatif(?::\$true)?", re.I
)


def rehearsal(program: str, args: list[str]) -> bool:
    """``--dry-run`` and ``--help``: the tool says what it would do and does nothing."""
    own = args[: args.index("--")] if "--" in args else args
    if program == "rsync" and any(re.fullmatch(r"-[A-Za-z]*n[A-Za-z]*", a) for a in own):
        return True
    return any(_REHEARSAL.fullmatch(a) for a in own)


def tool_delete(program: str, args: list[str], own: bool = False) -> str:
    """The kind of delete a command line does, in fixed words, or "". ``own`` is True for a
    function of the script itself, whose body is read anyway."""
    line = " ".join(a for a in args if a and not re.search(r"\s", a))
    if program == "git":
        return "saved work" if _GIT.search(line) and not rehearsal(program, args) else ""
    if rehearsal(program, args):
        return ""
    if program in ("ansible", "lftp", "surreal"):
        line = " ".join(args)
    for names, pattern, what in _OTHERS:
        if program in names and re.search(pattern, line):
            return what
    if program in ("redis-cli", "valkey-cli", "keydb-cli"):
        return ""  # what follows "set" is data
    if "/dev/null" in args and (program == "mv" or program == "cp" and args[-1] != "/dev/null"):
        return "a file delete"
    if program == "truncate" and not all(
        re.search(r"\.(?:log|txt|out|tmp)$", a) for a in args if not a.startswith("-") and a != "0"
    ):
        return "a file delete" if re.search(r"(?:-s|--size)[= ]?0(?: |$)", line) else ""
    if _CMDLET.fullmatch(program):
        if program == "remove-itemproperty" or program not in _CMDLETS_FINE:
            return "a delete command"
        return ""
    if own or program in QUIET_TOOLS or program in _OWN_RULES:
        return ""
    if program == "sc" or program in ("reg", "net", "wmic", "vssadmin", "schtasks", "netsh"):
        hit = re.search(r"(?i)(?:^| )/?delete(?: |$)", line)
        return "a delete command" if hit and not re.match(r"(?i)query ", line) else ""
    if len(program) < 100 and _NAMED_DELETE.fullmatch(program):
        return "a delete command"
    if _DATA_WORDS.search(line):
        return "a database wipe"
    return "a delete command" if _says_delete(args) else ""


def _says_delete(args: list[str]) -> bool:
    before = ""
    plain = 0
    for word in args[:200]:
        if len(word) > 200:
            continue
        if word == "--":
            return False
        if word[:1] in "-/" or not word:
            if _FLAG.fullmatch(word):
                return True
            before = word
            continue
        value = before[:1] == "-" and not _SWITCHES.fullmatch(before)
        before = word
        if value or re.search(r"[\s/=]", word):
            plain += 0 if value else 1
            continue
        last = re.split(r"[:.]", word)[-1]
        if (
            _VERB.fullmatch(last)
            and not re.fullmatch(r"[\w-]+\.[a-z]{2,4}", word)
            or (re.fullmatch(r"\w+\.(?:destroy|delete|remove)", word))
        ):
            return True
        if word.lower() in _NAMES_FOLLOW or last.lower() in _NAMES_FOLLOW or plain >= 4:
            # What follows is a name; a flag such as --delete still counts.
            return any(_FLAG.fullmatch(a) for a in args[args.index(word) :])
        plain += 1
    return False


# ─── code in other languages ─────────────────────────────────────────────

CODE_ENDINGS = {
    ".go": "code", ".rs": "code", ".java": "code", ".kt": "code", ".kts": "code", ".cs": "code",
    ".csx": "code", ".fsx": "code", ".lua": "code", ".r": "code", ".jl": "code", ".exs": "code",
    ".ex": "code", ".swift": "code", ".groovy": "code", ".tcl": "code", ".exp": "code",
    ".scpt": "code", ".applescript": "code", ".dart": "code",
}  # fmt: skip
CODE_RUNNERS = frozenset(
    "lua luajit rscript julia elixir iex swift groovy tclsh wish expect osascript kotlin scala dart nim crystal "
    "dotnet-script csi fsi".split()
)
CODE_DELETES = re.compile(
    r"\bos\.(?:Remove|RemoveAll|Truncate)\s*\(\s*(?P<a>[^)\n]*)|"
    r"\b(?:fs::)?remove_(?:file|dir|dir_all)\s*\(\s*(?P<b>[^)\n]*)|"
    r"\bFiles\.(?:delete|deleteIfExists)\s*\(|\bFileUtils\.(?:delete|forceDelete|cleanDirectory)\w*\s*\(|"
    r"\bnew\s+File\s*\([^)\n]*\)\s*\.\s*delete\w*\s*\(|\.\s*(?:deleteDir|deleteRecursively|deleteOnExit)\s*\(|"
    r"\b(?:File|Directory)\.Delete\s*\(|\bos\.remove\s*\(|\bfile\.remove\s*\(|\bunlink\s*\(|"
    r"\bremoveItem\s*\(|\bFile\.rm(?:_rf|dir)?!?\s*\(?|\bfile\s+delete\b|(?<![\w.])rm\s*\(\s*\"|"
    r"\bdelete(?:Sync)?\s*\(\s*recursive\s*:"
)
CODE_COMMANDS = re.compile(
    r"\b(?:exec\.Command(?:Context)?|ProcessBuilder|Command::new|os\.execute|io\.popen|system2?|System\.cmd|"
    r"Process\.Start|\.exec|exec|run)\s*\(\s*(?:\w+\s*,\s*)?(?P<list>(?:\[|List\.of\(|`)?\s*"
    r"(?P<q>[\"'`])[^\n]{0,500}?(?P=q)(?:\s{0,9},\s{0,9}\[?\s{0,9}(?P<r>[\"'`])[^\n]{0,300}?(?P=r)){0,20})"
    r"(?P<more>(?:\s{0,40}\)\s{0,40}\.args?\s{0,9}\([^)\n]{0,300}){0,20})|"
    r"\bdo shell script \"(?P<osa>[^\"\n]*)\"|^[ \t]{0,40}spawn[ \t]{1,9}(?P<spawn>[^\n]+)",
    re.M,
)

# ─── Python and JavaScript libraries ─────────────────────────────────────

PY_SERVICES = frozenset(
    "boto3 botocore aioboto3 google googleapiclient azure docker kubernetes github gitlab stripe pymongo "
    "motor elasticsearch opensearchpy pinecone chromadb qdrant_client weaviate pymilvus minio digitalocean "
    "hcloud cloudflare CloudFlare dropbox supabase firebase_admin openstack libvirt proxmoxer ftplib paramiko "
    "fsspec s3fs gcsfs hdfs twilio shopify heroku3 hvac consul etcd3 cassandra neo4j influxdb_client "
    "meilisearch algoliasearch typesense clickhouse_connect snowflake pysftp smbclient webdav3".split()
)
PY_WIPES = frozenset(
    "drop_all flushall flushdb drop_database drop_table drop_tables drop_collection drop_index drop_schema "
    "drop_keyspace drop_dataset".split()
)
PY_CHAINS = frozenset("objects query table from_ collection query_set".split())
PY_VERB = re.compile(
    r"(?:begin_)?(?:delete|destroy|terminate|purge|wipe)(?:_[a-z]\w*)?|undefine|drop"
)
PY_FINE = re.compile(
    r"delete_(?:message|message_batch|messages|cookie|cookies|webhook|session|reaction|"
    r"text|column|columns|rows?|tag|tags|all_cookies)"
)

JS_WIPES = re.compile(
    r"\.\s*(?!removeItem)(?P<m>flush(?:all|db|All|Db|DB)|dropDatabase|dropTable(?:IfExists)?|dropAllTables|dropSchema|"
    r"(?:delete|destroy|terminate|purge|remove|drop)(?:Bucket|Database|Table|Collection|Index|Cluster|Volume|"
    r"Instances?|Namespace\w*|Repository|Droplet|Server|Stack|Snapshot|Object|Objects|Blob|Container|User|Users|"
    r"Item|Customer|Dataset|Topic|Queue)|truncate)\s*\(|"
    r"\bsequelize\s*\.\s*drop\s*\(|\.\s*sync\s*\(\s*\{[^}]{0,80}\bforce\s*:\s*true|"
    r"\.\s*collection\s*\([^()\n]{0,200}\)\s*\.\s*drop\s*\(|"
    r"\.\s*destroy\s*\(\s*\{[^;]{0,120}(?:where\s*:\s*\{\s*\}|truncate\s*:\s*true)|"
    r"\b(?:knex|db|trx)\s*\(\s*['\"`][\w.]+['\"`]\s*\)\s*(?:\.\s*where\w*\s*\([^()\n]{0,200}\)\s*)?\.\s*del(?:ete)?\s*\(|"
    r"\.\s*from\s*\(\s*['\"`][\w.]+['\"`]\s*\)\s*\.\s*(?:delete|remove)\s*\(|"
    r"\.\s*doc\s*\([^()\n]{0,200}\)\s*\.\s*delete\s*\(|"
    r"\b(?:db|tx|database)\s*\.\s*delete\s*\(\s*[A-Za-z_][\w.]*\s*\)(?!\s*\.\s*where)|"
    r"\b(?:stripe|octokit|twilio|cloudflare|docker|github|gitlab|heroku)\b(?:\s*\.\s*\w+){1,4}\s*\.\s*(?:del|delete|remove|destroy)\w*\s*\(|"
    r"\.\s*get(?:Container|Volume|Network)\s*\([^()\n]{0,200}\)\s*\.\s*remove\s*\(|"
    r"\.\s*request\s*\(\s*['\"`]DELETE\s"
)
JS_COMMANDS = re.compile(r"\bnew\s+(?:Delete(?!Message)|Terminate|Purge)[A-Z]\w*Command\b")
JS_SQL = re.compile(
    r"(?<![\w$])(?:sql|\$executeRaw|\$queryRaw|db|query)\s*(?:<[^>\n]*>)?`([^`]{6,4000})`"
)
JS_FILE_NAMES = "rm|rmSync|rmdir|rmdirSync|unlink|unlinkSync|remove|removeSync|emptyDir|emptyDirSync|truncateSync"


def js_ready(text: str) -> str:
    """The same code with the other ways to name ``fs`` and its functions written out."""
    text = re.sub(
        r"\brequire\(\s*(['\"])(?:node:)?fs\1\s*\)\s*\.\s*promises\b(?!\s*\.)",
        "require('fs/promises')",
        text,
    )
    fs = r"['\"](?:node:)?(?:fs(?:/promises)?|fs-extra|graceful-fs)['\"]"
    text = re.sub(rf"\brequire\(\s*{fs}\s*\)(?=\s*\.)", "fs", text) if "require(" in text else text
    if re.search(fs, text) or re.search(r"\bfs\s*\.", text):
        if not re.search(fs, text):
            text += "\n'fs'"
        for name in set(
            re.findall(
                rf"(?:import\s*\*\s*as\s+|import\s+|(?:const|let|var)\s+)([\w$]{{1,80}})\s{{0,9}}(?:from\s{{0,9}}|=\s{{0,9}}require\(\s{{0,9}}){fs}",
                text,
            )
        ):
            if name != "fs":
                text = re.sub(rf"(?<![\w$.]){re.escape(name)}(?=\s*\.)", "fs", text)
        for inside in re.findall(
            rf"\{{([^{{}}]{{1,2000}})\}}\s*(?:from\s*|=\s*require\(\s*){fs}", text
        ):
            for real, name in re.findall(rf"\b({JS_FILE_NAMES})\s*(?::|\sas\s)\s*([\w$]+)", inside):
                text = re.sub(rf"(?<![\w$.]){re.escape(name)}(?=\s*\()", real, text)
    for name in set(
        re.findall(
            r"(?<![\w$])([\w$]{1,80})\s{0,9}(?:from\s{0,9}|=\s{0,9}require\(\s{0,9})['\"](?:rimraf|del|trash)['\"]",
            text,
        )
    ):
        text = re.sub(rf"(?<![\w$.]){re.escape(name)}(?:\.sync)?(?=\s*\()", "rimraf", text)
    text = re.sub(
        r"\brequire\(\s*['\"](?:rimraf|del|trash)['\"]\s*\)(?:\.\w+)?(?=\s*\()", "rimraf", text
    )
    process = r"['\"](?:node:)?child_process['\"]"
    for inside in re.findall(
        rf"\{{([^{{}}]{{1,2000}})\}}\s*(?:from\s*|=\s*require\(\s*){process}", text
    ):
        for real, name in re.findall(r"\b(exec\w*|spawn\w*)\s*(?::|\sas\s)\s*([\w$]+)", inside):
            text = re.sub(rf"(?<![\w$.]){re.escape(name)}(?=\s*\()", real, text)
    if "shelljs" in text or re.search(r"\bshell\.rm\b", text):
        text = re.sub(r"\bshell\s*\.\s*rm(?=\s*\()", "rmSync", text)
    return text
