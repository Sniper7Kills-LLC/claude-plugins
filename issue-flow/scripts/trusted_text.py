#!/usr/bin/env python3
"""Print the text of one issue or pull request that a person with write access wrote or accepted.

    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trusted_text.py" <number>
        [--repo <owner>/<name>] [--forge github|gitea] [--host <GitHub Enterprise host>] [--raw]

The output is one JSON object: number, kind, url, state, labels, author,
permission, accepted, reason, title, body, comments, heldBack and lookups. A held-back
item has an author, a kind and a URL, and no text.

`accepted` is true when a worker may read the title and the body:
  - the author has write access; or
  - a person with write access added `status:ready`, and no person without
    write access changed the title or the body after that. The text then has no
    HTML comments and no invisible characters.

Every failed lookup counts as no write access. Exit 1 and no output: the issue
or its comments are not readable, or the answer can come from a wrong server.

With `--raw`, the output is the body only, with no cleaning, to edit it and write it back.
It comes out only when the author and each editor have write access. If not, exit 1 and no
output. Gitea keeps no edit history, but lets only the author and a user with write access
to the issues or pull requests edit a body. So on Gitea, the author needs write access, and
no team can edit bodies without write access to the code.

On GitHub, the Git remotes of the checkout give the host. The answer must come from a
host of the remotes that name the repository. With `--host` or GH_HOST, the script
does not use the remotes.

references/forge.md links the documentation of each endpoint.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import quote, urlsplit

# `owner` is the Gitea name for the level above `admin`. GitHub does not send it.
WRITE = {"github": {"write", "maintain", "admin"},
         "gitea": {"write", "maintain", "admin", "owner"}}
ACCEPT_LABEL = "status:ready"
MAX_PAGES = 100
# The two Gitea messages that select the second permission lookup.
REFUSAL = "Only admins can query all permissions"
NO_ORGANIZATION = "repo is not owned by an organization"
# One status change can record the removal and the new label in two different seconds.
SWAP = timedelta(seconds=5)
# Characters that show nothing and that are not in the Unicode categories Cc and Cf.
INVISIBLE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\uffa0"
                       "\ufe00-\ufe0f\ufff0-\ufff8\U000e0000-\U000e0fff]")
EDITS_QUERY = """query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issueOrPullRequest(number: $number) {
      ... on Issue { lastEditedAt editor { login }
        userContentEdits(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { editedAt editor { login } } } }
      ... on PullRequest { lastEditedAt editor { login }
        userContentEdits(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { editedAt editor { login } } } }
    }
  }
}"""


class ReadError(Exception):
    """A forge call failed or returned an unexpected shape."""


def run_command(args):
    """Return (exit code, stdout, stderr) of one command."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        return 127, "", str(error)
    return done.returncode, done.stdout, done.stderr


def host_name(text):
    """Return a host as `gh` names it: without `www.`, and `github.com` for `ssh.github.com`."""
    name = re.sub(r"^www\.", "", text.lower())
    return "github.com" if name.endswith(".github.com") else name


def parse_remote(url):
    """Return (host, "owner/name", is SSH) of a Git URL in lower case, or None for a different form."""
    if re.match(r"[^/:]+:(?!//)", url):  # git@host:owner/name
        url = "ssh://" + url.replace(":", "/", 1)
    try:
        parts = urlsplit(url)
        host = host_name(parts.hostname or "")
    except ValueError:
        return None
    path = re.sub(r"\.git$", "", parts.path.strip("/"))
    if parts.scheme not in ("http", "https", "ssh") or path.count("/") != 1 or not re.fullmatch(r"\w[\w.-]*", host):
        return None
    return host, path.lower(), parts.scheme == "ssh"


def ssh_host(host, run):
    """Return a set with the GitHub host of an SSH host, or with None and its names when it is not certain.

    The host can be an alias. `gh` also asks `ssh -G` for the real name.
    """
    if host == "github.com":
        return {host}
    code, out, _ = run(["ssh", "-G", host])
    real = re.search(r"^hostname (\S+)", out, re.MULTILINE)
    if code != 0 or not real:
        return {None, host}
    real = host_name(real[1])
    if real in (host, "github.com"):
        return {real}
    # The real name can be an address for SSH only. Use the name that has a login.
    for name in (real, host):
        if run(["gh", "auth", "status", "--hostname", name])[0] == 0:
            return {name}
    return {None, host, real}


def github_host(repo=None, run=run_command):
    """Return (host, hosts) of the GitHub repository from the Git remotes.

    `gh api` does not read the host from the checkout, not even for `{owner}/{repo}`.
    It uses --hostname, then GH_HOST, then the only host with a login, then github.com.
    `host` is None to let `gh` select it: when GH_HOST is set, when no remote names the
    repository, and when its remotes have different hosts. Without `repo`, `gh` selects
    the repository.

    `hosts` has each host that can answer. It is empty when no host is certain: then each
    host can. The names of an SSH host that is not certain are in it, because `gh auth status`
    also fails for a login that it cannot check at this time.
    """
    if os.environ.get("GH_HOST"):
        return None, set()
    name = (repo or os.environ.get("GH_REPO") or "").lower()
    remotes = [parse_remote(line.split("\t")[-1].split(" ")[0])
               for line in run(["git", "remote", "-v"])[1].splitlines()]
    found = {(host, is_ssh) for host, path, is_ssh in filter(None, remotes) if name in ("", path)}
    groups = [ssh_host(host, run) if is_ssh else {host} for host, is_ssh in found]
    hosts = set().union(*groups)
    certain = set().union(*(group for group in groups if None not in group))
    if not certain:
        return None, set()
    if len(certain) == 1 and None not in hosts:
        return min(certain), certain
    if not name:  # Only `gh` knows which of the repositories it selects.
        selected = parse_remote(run(["gh", "repo", "view", "--json", "url", "--jq", ".url"])[1].strip())
        if not selected:
            raise ReadError("the Git remotes have more than one host, and gh selects no repository; pass --repo.")
        return selected[0], {selected[0]}
    return None, hosts - {None}


def clean(text):
    """Return `text` without invisible characters and without HTML comments."""
    text = INVISIBLE.sub("", text or "")
    text = "".join(c for c in text if c in "\n\r\t" or unicodedata.category(c) not in ("Cc", "Cf"))
    previous = None
    while text != previous:  # A removal can join two halves into a new comment.
        previous = text
        text = re.sub(r"<!--.*?(-->|\Z)", "", text, flags=re.DOTALL)
    return text


def when(text):
    """Return the time of a forge timestamp. Gitea sends an offset, and GitHub sends `Z`."""
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def login_of(record, key="user"):
    return ((record or {}).get(key) or {}).get("login")


class Reader:
    def __init__(self, forge, repo=None, host=None, run=run_command, hosts=()):
        self.forge, self.repo, self.host, self.run, self.hosts = forge, repo, host, run, hosts
        self.permissions, self.lookups = {}, {}
        self.writers = False  # False: not read yet. None: not usable.
        self.own = False  # The login of the Gitea token. False: not read yet.

    def call(self, *args):
        """Return the JSON of one `gh api` or `tea api` call."""
        command = ["gh" if self.forge == "github" else "tea", "api"]
        if self.forge == "github" and self.host and self.host != "github.com":
            command += ["--hostname", self.host]
        return self.output(command + list(args))

    def output(self, command):
        """Return the JSON that one command prints."""
        code, out, err = self.run(command)
        if code != 0:
            raise ReadError(err.strip() or out.strip() or f"exit {code}")
        try:
            return json.loads(out)
        except ValueError:
            raise ReadError(f"the response is not JSON: {out[:200]!r}")

    def check_login(self):
        """Gitea: raise ReadError when `tea` can ask a server that is not the server of the checkout.

        When no login matches the checkout, `tea` uses its default login and prints no
        message about it. `{owner}` and `{repo}` are then empty, so this call finds no
        repository. With logins for one server only, `tea` has no other server to ask.
        """
        logins = self.output(["tea", "logins", "list", "--output", "json"])
        if len({urlsplit(login["url"]).netloc.lower() for login in logins}) < 2:
            return
        try:
            found = "full_name" in self.call("/repos/{owner}/{repo}")
        except (ReadError, TypeError):
            found = False
        if not found:
            raise ReadError("tea has logins for more than one server, and no login matches the checkout")

    def path(self, tail):
        return f"{'' if self.forge == 'github' else '/'}repos/{self.repo or '{owner}/{repo}'}/{tail}"

    def pages(self, tail):
        """Return all rows of a list endpoint.

        The loop stops at a page with no new row, because the Gitea comment list
        ignores the page number.
        """
        rows, seen = [], set()
        size = "per_page=100" if self.forge == "github" else "limit=50"
        for page in range(1, MAX_PAGES + 1):
            batch = self.call(self.path(f"{tail}?{size}&page={page}"))
            if batch is None and self.forge == "gitea":
                batch = []  # The Gitea timeline sends `null` for an empty page.
            if not isinstance(batch, list):
                raise ReadError(f"{tail}: {batch}")
            batch = [row for row in batch if row is not None]
            new = [row for row in batch if json.dumps(row, sort_keys=True) not in seen]
            if not new:
                return rows
            seen.update(json.dumps(row, sort_keys=True) for row in new)
            rows += new
        raise ReadError(f"{tail}: more than {MAX_PAGES} pages")

    def permission(self, login):
        """Return the permission of `login`, or None for a deleted account or a failed lookup."""
        if not login or login.lower() == "ghost":
            return None
        if login not in self.permissions:
            self.permissions[login] = None
            try:
                answer = self.call(self.path(f"collaborators/{quote(login, safe='')}/permission"))
                if isinstance(answer, dict) and "permission" in answer:
                    self.permissions[login] = answer["permission"]
                    self.lookups[login] = "permission endpoint"
                else:
                    text = str(answer.get("message", answer) if isinstance(answer, dict) else answer)
                    writers = self.assignees() if self.forge == "gitea" and text.startswith(REFUSAL) else None
                    if writers is None:
                        raise ReadError(text)
                    self.permissions[login] = "write" if login.lower() in writers else None
                    self.lookups[login] = "assignees list"
            except ReadError as error:
                print(f"trusted_text: no permission for {login}: {error}", file=sys.stderr)
            if self.forge == "gitea" and self.permissions[login] not in WRITE["gitea"]:
                self.own_permission(login)
        return self.permissions[login]

    def own_permission(self, login):
        """Gitea: when `login` is the login of the token, read its access to the code.

        The permission endpoint answers `read` for a person whose write access comes
        from a team only. The repository record counts the teams, but only for the
        login of the token.
        """
        try:
            if self.own is False:
                self.own = None
                self.own = self.call("/user")["login"].lower()
            if login.lower() != self.own:
                return
            rights = self.call(self.path("").rstrip("/"))["permissions"]
            for name, permission in (("admin", "admin"), ("push", "write")):
                if rights.get(name) is True:
                    self.permissions[login] = permission
                    self.lookups[login] = "repository permissions of the token"
                    return
        except (ReadError, AttributeError, KeyError, TypeError) as error:
            print(f"trusted_text: no access record for {login}: {error}", file=sys.stderr)

    def assignees(self):
        """Return the Gitea logins with write access from the assignees list, or None.

        Gitea lets a `write` collaborator read this list. For an organization it
        also lists a team that can only read pull requests, so only the list of
        a repository that a user owns is used. The list has no pages.
        """
        if self.writers is False:
            self.writers = None
            try:
                teams = self.call(self.path("teams"))
                if isinstance(teams, dict) and teams.get("message") == NO_ORGANIZATION:
                    self.writers = {row["login"].lower() for row in self.call(self.path("assignees"))}
            except (ReadError, AttributeError, KeyError, TypeError) as error:
                print(f"trusted_text: no assignees list: {error}", file=sys.stderr)
        return self.writers

    def can_write(self, login):
        return self.permission(login) in WRITE[self.forge]

    def history(self, number):
        """Return the status label changes and the title renames, oldest first.

        A label change is (time, actor, label, added). A rename has the label None.
        """
        found = []
        if self.forge == "github":
            for event in self.pages(f"issues/{number}/events"):
                kind, actor = event.get("event"), login_of(event, "actor")
                if kind in ("labeled", "unlabeled"):
                    found.append((when(event["created_at"]), actor, event["label"]["name"], kind == "labeled"))
                elif kind == "renamed":
                    found.append((when(event["created_at"]), actor, None, False))
        else:
            for event in self.pages(f"issues/{number}/timeline"):
                if event.get("type") == "label" and event.get("label"):
                    found.append((when(event["created_at"]), login_of(event), event["label"]["name"],
                                  event.get("body") == "1"))
                elif event.get("type") == "change_title":
                    found.append((when(event["created_at"]), login_of(event), None, False))
        return sorted(found, key=lambda row: row[0])

    def accepted_at(self, history):
        """Return the time of the acceptance in force, or None.

        The loop changes one status label for a different one, and it can set
        `status:ready` again. Such a change is not a new acceptance, or it would
        hide an earlier edit. A new acceptance is `status:ready` on an issue that
        had no status label. The first `status:ready` also counts.
        """
        present, accepted, index, removed = set(), None, 0, None
        while index < len(history):
            time = history[index][0]
            group = [row for row in history[index:] if row[0] == time]
            index += len(group)
            bare = not present and (removed is None or time - removed > SWAP)
            for _, actor, label, added in group:
                if added and label == ACCEPT_LABEL and (accepted is None or bare) and self.can_write(actor):
                    accepted = time
            for _, _, label, added in sorted(group, key=lambda row: row[3]):
                if label and label.startswith("status:"):
                    (present.add if added else present.discard)(label)
                    removed = removed if added else time
        return accepted

    def body_edits(self, number, url, every_page=False):
        """Return (time, editor) for each edit of the body. Gitea keeps no such record.

        Without `every_page`, a history of more than 100 edits is a failure.
        """
        if self.forge != "github":
            return []
        match = re.search(r"//[^/]+/([^/]+)/([^/]+)/", url)
        if not match:
            raise ReadError(f"no repository in {url!r}")
        found, cursor = [], []
        for _ in range(MAX_PAGES):
            answer = self.call("graphql", "-f", f"query={EDITS_QUERY}", "-f", f"owner={match[1]}",
                               "-f", f"name={match[2]}", "-F", f"number={number}", *cursor)
            try:
                if answer.get("errors"):
                    raise ReadError(str(answer["errors"]))
                item = answer["data"]["repository"]["issueOrPullRequest"]
                edits = item["userContentEdits"]
                found += [(when(edit["editedAt"]), login_of(edit, "editor")) for edit in edits["nodes"]]
                if item.get("lastEditedAt"):
                    found.append((when(item["lastEditedAt"]), login_of(item, "editor")))
                if not edits["pageInfo"]["hasNextPage"]:
                    return found
                if not every_page:
                    raise ReadError("more than 100 edits")
                cursor = ["-f", f"after={edits['pageInfo']['endCursor']}"]
            except (AttributeError, KeyError, TypeError, ValueError):
                raise ReadError(f"unexpected edit history: {answer}")
        raise ReadError(f"more than {MAX_PAGES} pages of edits")

    def acceptance(self, number, url, labels):
        """Return (accepted, reason) for an item whose author has no write access."""
        if not any(label.startswith("status:") for label in labels):
            return False, "the author has no write access, and the item has no status label"
        if self.forge == "gitea" and re.search(r"/pulls?/\d+$", url):
            return False, "Gitea gives no complete label history for a pull request"
        try:
            history = self.history(number)
            since = self.accepted_at(history)
            if since is None:
                return False, f"no person with write access added {ACCEPT_LABEL}"
            changes = self.body_edits(number, url)
            changes += [(time, actor) for time, actor, label, _ in history if label is None]
        except (AttributeError, ReadError, KeyError, TypeError, ValueError) as error:
            return False, f"the history is not readable: {error}"
        if any(time >= since and not self.can_write(who) for time, who in changes):
            return False, f"edited after {ACCEPT_LABEL} by a person without write access"
        return True, f"a person with write access added {ACCEPT_LABEL}"

    def comments(self, number, is_pr):
        """Yield (kind, record) for every comment and review."""
        for record in self.pages(f"issues/{number}/comments"):
            yield "comment", record
        if not is_pr:
            return
        reviews = self.pages(f"pulls/{number}/reviews")
        for record in reviews:
            yield "review", record
        if self.forge == "github":
            tails = [f"pulls/{number}/comments"]
        else:
            tails = [f"pulls/{number}/reviews/{review['id']}/comments" for review in reviews]
        for tail in tails:
            for record in self.pages(tail):
                yield "review-comment", record

    def item(self, number):
        """Return the record of an issue or a pull request, from a permitted server."""
        item = self.call(self.path(f"issues/{number}"))
        if not isinstance(item, dict) or "body" not in item:
            raise ReadError(f"issue {number}: {item}")
        url, author = item.get("html_url", ""), login_of(item)
        answered = host_name(urlsplit(url).hostname or "")
        if self.hosts and answered not in self.hosts:
            raise ReadError(f"the repository is on {' or '.join(sorted(self.hosts))}, and the answer is from "
                            f"{answered or 'an unknown host'}. To select the server, set GH_HOST.")
        return item

    def teams_can_edit_without_code(self, is_pr):
        """Gitea: True when a team can edit these bodies and cannot write the code."""
        teams = self.call(self.path("teams"))
        if isinstance(teams, dict) and teams.get("message") == NO_ORGANIZATION:
            return False
        unit = "repo.pulls" if is_pr else "repo.issues"
        try:
            return any(team["units_map"].get(unit) in WRITE["gitea"]
                       and team["units_map"].get("repo.code") not in WRITE["gitea"] for team in teams)
        except (AttributeError, KeyError, TypeError):
            raise ReadError(f"the teams are not readable: {teams}")

    def raw(self, number):
        """Return the body with no cleaning, when only people with write access wrote it."""
        item = self.item(number)
        url, author = item.get("html_url", ""), login_of(item)
        if not self.can_write(author):
            raise ReadError(f"--raw: the author {author} has no write access")
        if self.forge == "github":
            outside = {str(who) for _, who in self.body_edits(number, url, every_page=True)
                       if not self.can_write(who)}
            if outside:
                raise ReadError(f"--raw: edited by {', '.join(sorted(outside))}, with no write access")
        elif self.teams_can_edit_without_code(bool(re.search(r"/pulls?/\d+$", url))):
            raise ReadError("--raw: a team can edit this body and has no write access to the code, "
                            "and Gitea gives no edit history")
        return item["body"] or ""

    def read(self, number):
        item = self.item(number)
        url, author = item.get("html_url", ""), login_of(item)
        is_pr = bool(item.get("pull_request") or re.search(r"/pulls?/\d+$", url))
        labels = [label["name"] for label in item.get("labels") or []]
        result = {"number": number, "kind": "pr" if is_pr else "issue", "url": url,
                  "state": item.get("state"), "labels": labels, "author": author,
                  "permission": self.permission(author), "title": item.get("title"),
                  "body": item.get("body") or "", "comments": [], "heldBack": []}
        if self.can_write(author):
            result["accepted"], result["reason"] = True, "the author has write access"
        else:
            result["accepted"], result["reason"] = self.acceptance(number, url, labels)
            if result["accepted"]:
                result["title"], result["body"] = clean(result["title"]), clean(result["body"])
            else:
                result["title"] = result["body"] = None
                result["heldBack"].append({"author": author, "kind": "body", "url": url})
        for kind, record in self.comments(number, is_pr):
            who, body, state = login_of(record), record.get("body") or "", record.get("state")
            if not body and state not in ("APPROVED", "CHANGES_REQUESTED", "REQUEST_CHANGES"):
                continue
            entry = {"author": who, "kind": kind, "url": record.get("html_url", "")}
            if not self.can_write(who):
                result["heldBack"].append(entry)
                continue
            entry["body"] = body
            entry.update({key: record[key] for key in ("state", "path", "line") if record.get(key)})
            # Gitea names the line `position`. On GitHub, `position` is an offset in the diff.
            if self.forge == "gitea" and "line" not in entry and record.get("position"):
                entry["line"] = record["position"]
            result["comments"].append(entry)
        result["lookups"] = self.lookups  # login: the lookup that gave its permission
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("number", type=int)
    parser.add_argument("--repo", help="owner/name; the default is the repository of the checkout")
    parser.add_argument("--forge", choices=("github", "gitea"), default="github")
    parser.add_argument("--host", help="the GitHub host; the default is the host of the Git remotes")
    parser.add_argument("--raw", action="store_true",
                        help="print the body only, with no cleaning, to edit it")
    args = parser.parse_args(argv)
    host = args.host
    hosts = {host} if host == "github.com" else set()  # `gh` gets no --hostname for github.com.
    try:
        if args.forge == "github" and not host:
            host, hosts = github_host(args.repo)
        reader = Reader(args.forge, args.repo, host, hosts=hosts)
        if args.forge == "gitea" and args.repo:
            reader.check_login()
        result = reader.raw(args.number) if args.raw else reader.read(args.number)
    except ReadError as error:
        hint = " The forge is github; for a Gitea repository, pass --forge gitea." if args.forge == "github" else ""
        if len(hosts) > 1:
            hint = (f" Git remotes on different hosts name this repository: {', '.join(sorted(hosts))}. "
                    "Pass --host <host>, or set GH_HOST.")
        elif host not in (None, "github.com", args.host):
            hint += f" The host from the Git remotes is {host}; to use a different one, pass --host."
        print(f"trusted_text: {error}{hint}", file=sys.stderr)
        return 1
    if args.raw:
        sys.stdout.write(result)
    else:
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
