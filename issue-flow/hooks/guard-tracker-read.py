#!/usr/bin/env python3
"""PreToolUse guard: refuse a `Bash` command that prints tracker text directly.

The PM and the worker read the body, the comments and the reviews of an issue or a
pull request through `scripts/trusted_text.py`, which drops the text of a person
without write access (skills/issue-flow/references/collaboration.md). Measured
before this guard: the PM also read that text with `gh` in 41 of 42 eval runs
(evals/BASELINE.md, #128).

The guard denies a `gh` or `tea` call that prints that text, and the reason gives
the permitted command. It allows reads of metadata, each write, and text inside a
quoted argument of a different command. A `jq` filter can make a read of metadata from
a read of text, and `Filter` decides that. It works only in a repository that has
`.issue-flow.json`. `ISSUE_FLOW_READ_GUARD` is `deny` (default) or `off`; set it
in `.claude/settings.json` and start a new session.

An internal fault allows the call, and so does the time limit in `hooks.json`. The guard stops the usual direct read. It is not
a sandbox. It does not see:

- a call inside a script file;
- a program that a variable names (`GH=gh; $GH issue view 5`);
- an endpoint whose `repos/` part is in a variable (`gh api $R/issues/5`);
- a GraphQL query from a variable, a command substitution or a file (`query="$Q"`,
  `query="$(cat ...)"`, `query=@<file>`, `--input`), because it can be a mutation;
- the first characters of a text that `jq` quotes in an error message;
- an MCP tool.

Command help, checked with gh 2.88.1 and tea 0.15.1: `gh api` and `tea api` use
GET, and use POST when the call has a field or a body and no `-X`.
"""

import json
import os
import re
import sys

SHELLS = {"bash", "sh", "zsh", "dash"}
# Words that can stand in front of a program and do not change what it prints.
KEYWORDS = {"!", "{", "}", "if", "then", "elif", "else", "while", "until", "do", "time", "coproc"}
WRAPPERS = {"rtk", "env", "command", "exec", "nohup", "nice", "timeout", "gtimeout", "stdbuf",
            "sudo", "xargs", "find", "caffeinate", "watch", "parallel"}
TEXT_FIELDS = {"body", "comments", "reviews", "latestReviews"}

GH_VALUES = {"-R", "--repo", "--json", "-q", "--jq", "-t", "--template", "-X", "--method",
             "-f", "--raw-field", "-F", "--field", "--input", "-H", "--header", "--hostname",
             "-L", "--limit", "-s", "--state", "-l", "--label", "-S", "--search",
             "-a", "--assignee", "-A", "--author", "-B", "--base", "--head", "-b", "--body",
             "--body-file", "--title", "--cache", "-p", "--preview"}
TEA_VALUES = {"-r", "--repo", "-l", "--login", "-R", "--remote", "-o", "--output",
              "-f", "--fields", "--field", "-F", "--Field", "--from", "-d", "--data", "--description",
              "-X", "--method", "-H", "--header", "-k", "--keyword", "-L", "--labels",
              "-m", "--milestones", "-A", "--author", "-a", "--assignee", "-M", "--mentions",
              "--owner", "--org", "--state", "-K", "--kind", "-p", "--page", "--limit", "--lm",
              "-u", "--until"}

# The API fields that hold tracker text, or a record with such text. The names are from the GitHub
# OpenAPI description, the Gitea 1.25.3 swagger file and the `gh --json` fields.
RECORD_FIELDS = set("""artifact base body body_html body_text changes comment comments commit
    dependent_issue description diff_hunk discussion dismissal_message dismissed_review forkee from head
    issue items latestReviews message milestone old_milestone parent parent_issue payload
    performed_via_github_app pinned_comment pull_request ref_comment ref_issue release repo repository
    review reviews source sub_issue text_matches tracked_time versions""".split())
# The jq functions that give a number, a boolean, a field name or nothing; those that give a part of
# their input; and those that give the result of their argument.
COUNTS = set("""length utf8bytelength type keys not has in inside contains startswith endswith test any
    all isempty empty null true false now range index rindex indices IN""".split())
PARTS = set("""select sort sort_by group_by unique unique_by min max min_by max_by reverse flatten del
    values objects arrays strings""".split())
RESULTS = {"map", "first", "last", "limit", "add", "pick"}

# ---------------------------------------------------------------- the shell


class Shell:
    """Split a shell command into pipelines of word lists, substitutions included."""

    def __init__(self, text):
        self.text, self.at, self.pipelines = text, 0, []

    def peek(self, token):
        return self.text.startswith(token, self.at)

    def take(self, token):
        if not self.peek(token):
            return False
        self.at += len(token)
        return True

    def until(self, end):
        """Return the text up to `end` and step over it; a missing `end` takes the rest."""
        found = self.text.find(end, self.at)
        found = len(self.text) if found < 0 else found
        part, self.at = self.text[self.at:found], found + len(end)
        return part

    def nested(self, text):
        inner = Shell(text)
        inner.commands()
        self.pipelines += inner.pipelines

    def expansion(self):
        """Read one `$(...)` or backtick substitution. Return False when none starts here."""
        if self.take("$(("):
            self.until("))")
        elif self.take("$("):
            self.commands(")")
        elif self.take("`"):
            start = self.at
            while self.at < len(self.text) and self.text[self.at] != "`":
                self.at += 2 if self.text[self.at] == "\\" else 1
            self.nested(self.text[start:self.at])
            self.at += 1
        else:
            return False
        return True

    def double_quoted(self):
        """Return the text of a double-quoted string after its opening quote."""
        parts = []
        while self.at < len(self.text) and not self.take('"'):
            if self.expansion():
                parts.append("$()")
                continue
            if self.text[self.at] == "\\" and self.text[self.at + 1:self.at + 2] in tuple('$`"\\\n'):
                self.at += 1  # The shell keeps the backslash before each other character.
                if self.peek("\n"):
                    self.at += 1
                    continue
            parts.append(self.text[self.at:self.at + 1])
            self.at += 1
        return "".join(parts)

    def heredocs(self, pending):
        for delimiter, quoted, words in pending:
            lines = []
            while self.at < len(self.text):
                line = self.until("\n")
                if line.lstrip("\t") == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            # The command of the here-document, and each command that its output is piped to.
            line = next((line for line in self.pipelines if any(part is words for part in line)), [words])
            after = line[next((at for at, part in enumerate(line) if part is words), 0):]
            if any(os.path.basename(" ".join(program_words(part)[:1])) in SHELLS for part in after):
                self.nested(body)
            elif not quoted:
                inner = Shell(body)
                while inner.at < len(inner.text):
                    if not inner.expansion():
                        inner.at += 2 if inner.peek("\\") else 1
                self.pipelines += inner.pipelines
        pending.clear()

    def commands(self, end=None):
        words, pipeline, pending = [], [], []
        word, redirect = None, False

        def add(part):
            nonlocal word
            word = (word or "") + part

        def finish_word():
            nonlocal word, redirect
            if word is not None:
                if not redirect:
                    words.append(word)
                word, redirect = None, False

        def finish_command(pipe=False):
            nonlocal words, pipeline, redirect
            finish_word()
            redirect = False
            if words:
                pipeline.append(words)
                words = []
            if not pipe and pipeline:
                self.pipelines.append(pipeline)
                pipeline = []

        while self.at < len(self.text):
            char = self.text[self.at]
            if self.take("\\\n"):
                continue
            if char == "\\":
                add(self.text[self.at + 1:self.at + 2])
                self.at += 2
            elif self.take("$'"):
                start = self.at
                while self.at < len(self.text) and self.text[self.at] != "'":
                    self.at += 2 if self.text[self.at] == "\\" else 1
                add(re.sub(r"\\(.)", lambda match: {"n": "\n", "t": "\t"}.get(match[1], match[1]),
                           self.text[start:self.at], flags=re.S))
                self.at += 1
            elif self.take("'"):
                add(self.until("'"))
            elif self.take('"'):
                add(self.double_quoted())
            elif self.expansion():
                add("$()")
            elif self.take("<(") or self.take(">("):
                self.commands(")")
                add("$()")
            elif self.take("<<<"):
                finish_word()
                redirect = True
            elif self.take("<<"):
                finish_word()
                self.take("-")
                while self.take(" ") or self.take("\t"):
                    pass
                match = re.compile(r"(\\?)(['\"]?)([^\s'\";|&<>()]+)\2").match(self.text, self.at)
                if match:
                    self.at = match.end()
                    pending.append((match[3], bool(match[1] or match[2]), words))
            elif char in "<>" or self.peek("&>"):
                if word is not None and word.isdigit():
                    word = None
                finish_word()
                self.at += 1
                while self.at < len(self.text) and self.text[self.at] in ">&|":
                    self.at += 1
                redirect = True
            elif char in " \t\r":
                finish_word()
                self.at += 1
            elif char == "#" and word is None:
                self.at = len(self.text) if "\n" not in self.text[self.at:] else self.text.index("\n", self.at)
            elif char == "\n":
                finish_word()
                self.at += 1
                owners = words
                finish_command(pipe=not owners and bool(pipeline))
                self.heredocs(pending)
            elif self.take("&&") or self.take("||") or self.take(";") or self.take("&"):
                finish_command()
            elif self.take("|&") or self.take("|"):
                finish_command(pipe=True)
            elif self.take("("):
                if word is None and not words:
                    self.commands(")")
                else:
                    finish_command()
            elif self.take(")"):
                finish_command()
                if end == ")":
                    return
            else:
                add(char)
                self.at += 1
        finish_command()


def program_words(words):
    """Return the words from the program on, without assignments, keywords and wrappers."""
    index = 0
    while index < len(words):
        word = words[index]
        if word == "function":
            index += 2
            continue
        if re.match(r"\w+(\[[^\]]*\])?\+?=", word) or word in KEYWORDS:
            index += 1
            continue
        if os.path.basename(word) not in WRAPPERS:
            break
        # A wrapper takes options of many forms, so find the program that it starts.
        for later in range(index + 1, len(words)):
            if os.path.basename(words[later]) in {"gh", "tea", "jq", "eval", *SHELLS}:
                return words[later:]
        return []
    return words[index:]


# ---------------------------------------------------------------- the calls


def split_flags(args, value_flags):
    """Return (positionals, {flag: [values]}); a switch has the value True."""
    positionals, flags, index = [], {}, 0
    while index < len(args):
        arg = args[index]
        index += 1
        if not arg.startswith("-") or arg == "-":
            positionals.append(arg)
            continue
        name, equals, value = arg.partition("=")
        if not arg.startswith("--") and len(arg) > 2 and arg[:2] in value_flags:
            name, equals, value = arg[:2], "=", arg[2:].removeprefix("=")
        if name not in value_flags:
            value = True
        elif not equals:
            value = args[index] if index < len(args) else True
            index += 1
        flags.setdefault(name, []).append(value)
    return positionals, flags


def values(flags, *names):
    return [value for name in names for value in flags.get(name, []) if value is not True]


def asks_for_text(flags, following, *names):
    """True when a field list names a text field or is in a variable, and no `jq` filter drops the text."""
    fields = {field.strip() for value in values(flags, *names) for field in value.split(",")}
    text = fields & TEXT_FIELDS or any("$" in field for field in fields)
    return bool(text) and not filtered(values(flags, "-q", "--jq"), following)


class Filter:
    """Follow the API answer through a jq filter. What the filter prints decides, not its words.

    Each method reads one part of the filter for the input `value`. It returns True when the result can
    be a record: the answer, a part of it, a field of RECORD_FIELDS, or a variable of the shell. Every
    other field, and every function of values that are not records, gives metadata.

    A ValueError refuses the filter. It occurs when a record goes into an object, a string or an unknown
    function (`tostring`, `to_entries`, `debug`), because the guard cannot follow it there. It also
    occurs for syntax that the guard does not know: an assignment, a comment, `def`, `reduce`,
    `foreach`, or a pattern after `as`.
    """

    TOKEN = re.compile(r'\s*("|[$@]\w+|\.\.|\.?[A-Za-z_]\w*|\d+(?:\.\d+)?|//|[=!<>]=|[-+*/%|,;:.?()\[\]{}<>]|\Z)')
    JOINS = {"+", "-", "*", "/", "%", "catch"}
    TESTS = {"and", "or", "==", "!=", "<", ">", "<=", ">="}

    def __init__(self, text, variables, comment_count):
        self.text, self.at, self.token = text, 0, None
        self.variables, self.comment_count = dict(variables), comment_count

    def next(self, *expected):
        match = self.TOKEN.match(self.text, self.at)
        if not match or expected and match[1] not in expected:
            raise ValueError("unknown syntax")
        self.at, self.token = match.end(), match[1]
        return self.token

    def peek(self, character):
        return self.text[self.at:].lstrip().startswith(character)

    def pipe(self, value, *ends):
        """Read a filter up to one of `ends`."""
        done = part = test = False
        last = None  # The result of the last operand; None when an operand must follow.
        while True:
            token = self.next()
            if token in ends or token in ("|", ",", "//"):
                done, part, test = done or not test and bool(part or last), False, False
                if token in ends:
                    return done
                if token == "|":
                    value, done = done, False
                last = None
            elif last is None and token in ("-", "try"):
                continue
            elif token in self.JOINS | self.TESTS:
                part, last, test = part or last, None, test or token in self.TESTS
            elif token == "as":
                name = self.next()
                # An inner scope can use the name again, so a name that had a record keeps it.
                self.variables[name] = last or self.variables.get(name, False)
                self.next("|")
                return self.pipe(value, *ends) or done or bool(part)
            elif token[:1] == "." and token != "..":
                last = value if last is None else last
                if token != ".":
                    last = self.field(last, token[1:])
                elif self.peek('"'):
                    self.next()
                    last = self.field(last, self.string(value))
            elif token == "[" and last is not None:
                last = self.index(value, last)
            elif token != "?":
                if last is not None:
                    raise ValueError("no operator")
                last = self.operand(token, value)

    def operand(self, token, value):
        if token in ("(", "["):
            return self.pipe(value, ")" if token == "(" else "]")
        if token == '"':
            self.string(value)
            return False
        if token == "{":
            return self.object(value)
        if token == "if":
            result = False
            while self.token != "else" and self.token != "end":
                self.pipe(value, "then")
                result = self.pipe(value, "elif", "else", "end") or result
            return result or (self.pipe(value, "end") if self.token == "else" else value)
        if token[:1] == "$":
            return self.variables.get(token, True)
        if re.match(r"[A-Za-z_@]", token):
            return self.function(token, value)
        if token == "..":
            return value
        if not token[:1].isdigit():
            raise ValueError("no operand")
        return False

    def field(self, value, name):
        """Return the result of `.name`; `name` is None when jq computes it."""
        count = name == "comments" and self.comment_count
        return value and (name is None or name in RECORD_FIELDS and not count)

    def index(self, value, last):
        start = self.at
        if self.peek('"') and self.next():
            name = self.string(value)
            if self.next() == "]":
                return self.field(last, name)
            self.at = start
        self.pipe(value, "]", ":")
        while self.token == ":":
            self.pipe(value, "]", ":")
        return last

    def string(self, value):
        """Read a string after its first quote. Return its text, or None when it has an escape."""
        start, plain = self.at, True
        while self.text[self.at] != '"':
            self.at += 1
            if self.text[self.at - 1] == "\\":
                self.at, plain = self.at + 1, False
                if self.text[self.at - 1] == "(" and self.pipe(value, ")"):
                    raise ValueError("a record in a string")
        self.at += 1
        return self.text[start:self.at - 1] if plain else None

    def object(self, value):
        while self.next() != "}":
            if self.token == "(":
                record, key = False, self.pipe(value, ")")
            elif self.token[:1] == "$":
                record = key = self.variables.get(self.token, True)
            else:
                record, key = self.field(value, self.string(value) if self.token == '"' else self.token), False
            if self.next(":", ",", "}") == ":":
                record = self.pipe(value, ",", "}")
            if record or key:
                raise ValueError("a record in an object")
            if self.token == "}":
                break
        return False

    def function(self, name, value):
        results = []
        if self.peek("("):
            self.next()
            while not results or self.token == ";":
                results.append(self.pipe(value, ";", ")"))
        if name in ("input", "inputs"):
            return True
        if name in COUNTS:
            return False
        if name in PARTS or name in RESULTS and not results:
            return value
        if name not in RESULTS and (any(results) or value and not (name == "error" and results)):
            raise ValueError("a record in an unknown function")
        return any(results)


def jq_filter(words):
    """Return the filter and the variables of a `jq` command. The filter is "" when a file holds it."""
    words, variables = list(words), {}
    for option in ("--arg", "--argjson", "--slurpfile", "--rawfile"):
        while option in words:
            at = words.index(option)
            variables["$" + "".join(words[at + 1:at + 2])] = option in ("--slurpfile", "--rawfile")
            del words[at:at + 3]
    positionals, flags = split_flags(words, {"--indent"})
    from_file = any(re.match(r"--from-file|-\w*[fL]", flag) for flag in flags)
    return "" if from_file or not positionals else positionals[0], variables


def filtered(filters, following, comment_count=False):
    """True when the `--jq` value of a call and the `jq` commands after it print metadata only."""
    filters = [(expression, {}) for expression in filters[-1:]]
    for words in map(program_words, following):
        if not words or os.path.basename(words[0]) != "jq":
            break
        filters.append(jq_filter(words[1:]))
    record = True
    for expression, variables in filters:
        try:  # An empty filter prints its input.
            record = not expression.strip() or Filter(expression, variables, comment_count).pipe(record, "")
        except (ValueError, IndexError, RecursionError):
            return False
    return not record


def api_read(forge, endpoint, flags, following):
    """True when one `gh api` or `tea api` call prints tracker text."""
    body_flags = ("--input",) if forge == "gh" else ("-d", "--data")
    fields = ("-f", "--raw-field", "-F", "--field", "--Field")
    methods = values(flags, "-X", "--method")
    if endpoint == "graphql":
        queries = [value[6:] for value in values(flags, *fields) if value.startswith("query=")]
        # A string argument, for example a search text, selects no field.
        queries = [re.sub(r'"(?:\\.|[^"\\\n])*"', "", query) for query in queries]
        return any(not query.lstrip().startswith("mutation") and re.search(r"\bbody(Text|HTML)?\b", query)
                   for query in queries)
    if methods:
        method = methods[-1].upper()
    else:
        method = "POST" if any(name in flags for name in body_flags + fields) else "GET"
    if method != "GET" or "--silent" in flags:
        return False
    path = re.sub(r"^https?://[^/]+", "", endpoint.split("?")[0]).strip("/")
    path = re.sub(r"^api/v\d+/", "", path)
    # An event feed holds whole issues and comments. Gitea also gives a pull request by its two branches.
    feeds = (r"(?:^|/)repos/(?:[^/]+/){1,2}(?:(?:issues/)?events(?:/\d+)?$|"
             r"pulls/(?!comments/)[^\d$<{/][^/]*/.)|"
             r"^(?:search/|user/|orgs/[^/]+/)?issues$|/issues/search$")
    # A repeated slash does not hide a feed.
    whole = any(re.search(feeds, form) for form in (path, re.sub(r"//+", "/", path)))
    if not whole:
        match = re.search(r"(?:^|/)(?:repos/.+?|repositories/[^/]+)/(?:issues|pulls)(/.*)?$", path)
        if not match:
            return False
        # A different last part, for example `labels`, `files` or `<n>.diff`, holds no text.
        parts = (match[1] or "").split("/")[1:]
        if not all(re.fullmatch(r"\d+|.*[$<{].*(?<!\.diff)(?<!\.patch)|comments|reviews|timeline|parent|"
                                r"sub_issues|relates_to|artifacts|dependencies|blocked_by|blocking|blocks|"
                                r"pinned|times|", part) for part in parts):
            return False
    # `comments` is a number in each REST record, except in a timeline.
    return not filtered(values(flags, "-q", "--jq") if forge == "gh" else [], following,
                        comment_count=not path.endswith("/timeline"))


def gh_read(args, following=()):
    """True when `gh <args>`, piped to the commands of `following`, prints tracker text."""
    positionals, flags = split_flags(args, GH_VALUES)
    if "--help" in flags or "-h" in flags or len(positionals) < 2:
        return False
    group, action = positionals[0], positionals[1]
    if group == "api":
        return api_read("gh", action, flags, following)
    if group in ("issue", "pr") and action == "view":
        if "--web" in flags or "-w" in flags:
            return False
        return "--json" not in flags or asks_for_text(flags, following, "--json")
    if (group in ("issue", "pr") and action in ("list", "ls", "status")) or \
            (group == "search" and action in ("issues", "prs")):
        return asks_for_text(flags, following, "--json")
    return False


def tea_read(args, following=()):
    """True when `tea <args>`, piped to the commands of `following`, prints tracker text."""
    positionals, flags = split_flags(args, TEA_VALUES)
    if "--help" in flags or "-h" in flags or not positionals:
        return False
    group, rest = positionals[0], positionals[1:]
    action = rest[0] if rest else "list"
    if group == "api":
        return bool(rest) and api_read("tea", rest[0], flags, following)
    if group in ("comments", "comment", "c"):
        if not rest or action in ("add", "a", "edit", "e", "delete", "rm"):
            return False
        # `tea comments <n> <text>` adds a comment; without the text it lists them.
        return action in ("list", "ls") or (len(rest) < 2 and not values(flags, "-d", "--description"))
    if group in ("issues", "issue", "i"):
        writes = {"create", "c", "edit", "e", "reopen", "open", "close"}
    elif group in ("pulls", "pull", "pr"):
        writes = {"checkout", "co", "clean", "create", "c", "close", "reopen", "open", "edit", "e",
                  "review", "approve", "lgtm", "a", "reject", "merge", "m", "reply", "resolve",
                  "unresolve"}
    else:
        return False
    if action in ("list", "ls"):
        return asks_for_text(flags, following, "-f", "--fields")
    return action not in writes  # An index, or `review-comments`, prints the text.


def simple_commands(command):
    """Yield (words, following, prefix) for each command of `command`, also inside `eval` and `bash -c`.

    `words` start at the program, `following` are the later commands of the pipeline, and `prefix`
    are the assignments and wrappers in front of the program. `guard-unattended-merge.py` uses it too.
    """
    shell = Shell(command)
    shell.commands()
    for pipeline in shell.pipelines:
        for index, all_words in enumerate(pipeline):
            words = program_words(all_words)
            if not words:
                continue
            yield words, pipeline[index + 1:], all_words[:len(all_words) - len(words)]
            name = os.path.basename(words[0])
            inner = None
            if name == "eval":
                inner = " ".join(words[1:])
            elif name in SHELLS:
                for at, word in enumerate(words[1:-1], 1):
                    if re.fullmatch(r"-[a-z]*c[a-z]*", word):
                        inner = words[at + 1]
                        break
            if inner:
                yield from simple_commands(inner)


def find_read(command):
    """Return the first call in `command` that prints tracker text, or None."""
    for words, following, _ in simple_commands(command):
        name = os.path.basename(words[0])
        if name == "gh" and gh_read(words[1:], following):
            return " ".join(words)
        if name == "tea" and tea_read(words[1:], following):
            return " ".join(words)
    return None


# ---------------------------------------------------------------- the hook


def uses_issue_flow(start):
    """True when the repository of `start` has `.issue-flow.json`.

    A worker runs in a linked worktree, and the file can be untracked. The main
    checkout of that worktree then has the only copy.
    """
    path = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(path, ".issue-flow.json")):
            return True
        git = os.path.join(path, ".git")
        if os.path.exists(git):
            break
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent
    if not os.path.isfile(git):
        return False
    with open(git) as handle:
        admin = os.path.join(path, handle.read().removeprefix("gitdir:").strip())
    with open(os.path.join(admin, "commondir")) as handle:
        common = os.path.normpath(os.path.join(admin, handle.read().strip()))
    return os.path.isfile(os.path.join(os.path.dirname(common), ".issue-flow.json"))


def reason(call):
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "scripts", "trusted_text.py")
    return (
        f"issue-flow tracker-read guard: `{call[:200]}` prints issue or pull request text "
        "with no author check.\n\n"
        "**Read the text with the script:**\n"
        f'    python3 "{script}" <n> --repo <owner/name> --forge <github|gitea>\n\n'
        "If the script returns no text, ask the operator.\n\n"
        "For state and labels only, ask for those fields, for example "
        "`gh issue view <n> --json number,title,state,labels`. To list, ask for no `body`, "
        "`comments` or `reviews`, then read each number with the script. To cut `gh api` or "
        "`tea api` output, use a `jq` filter that names each field to print, for example "
        "`--jq '.[] | {number, state}'`.\n\n"
        "To edit a body that the loop maintains, read it with the same script and `--raw`, "
        "change the file, and write it back with `--body-file` (references/forge.md).\n\n"
        "The README of the issue-flow plugin tells a person how to change this check."
    )


def main():
    try:
        if os.environ.get("ISSUE_FLOW_READ_GUARD", "").strip().lower() in {"off", "0", "false", "no"}:
            return
        payload = json.load(sys.stdin)
        if payload.get("tool_name") != "Bash":
            return
        command = payload["tool_input"]["command"]
        if not re.search(r"\b(gh|tea)\b", command) or not uses_issue_flow(payload.get("cwd") or os.getcwd()):
            return
        call = find_read(command)
    except Exception:  # fail open: a broken guard must not stop the work
        return
    if call:
        json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                          "permissionDecision": "deny",
                                          "permissionDecisionReason": reason(call)}}, sys.stdout)


if __name__ == "__main__":
    main()
