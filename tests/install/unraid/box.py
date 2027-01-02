"""A pretend Unraid: a container with a Docker of its own and the code of Unraid's Docker page. Standard library only.

    shelf = Shelf("app-install", "7.3.6")
    with Box("7.3.6", {"ghcr.io/owner/app:latest": "the-image-to-test"}, scope="app-install", shelf=shelf) as box:
        box.apply("form.xml", {"Game Port": "10410"})      Apply on the form of a new container
        box.edit("app", {"Game Port": "10420"})            Edit and Apply on one that is there
        box.offer({"ghcr.io/owner/app:latest": "newer"})   the registry has a newer image now
        box.update("app")                                  "apply update" on the Docker tab

It has no way to the internet. Images come from this machine and are served inside under the names that the form uses. The shelf
holds them for all boxes of a run, so a large image is sent once and not into every box. close_all() takes it down.
There is nothing about one project in this folder. A project keeps its own checks beside it.
"""
import hashlib
import json
import os
import pathlib
import re
import shlex
import subprocess
import threading
import time
import urllib.request
import uuid

HERE = pathlib.Path(__file__).resolve().parent
VERSIONS = json.loads((HERE / "versions.json").read_text())
SCRIPTS = "/usr/local/emhttp/plugins/dynamix.docker.manager/scripts"
TEMPLATES = "/boot/config/plugins/dockerMan/templates-user"


class BoxError(Exception):
    """The box itself could not work, so nothing was tested."""


class Refused(Exception):
    """What a user does was refused: Unraid did not take the form, an update ended with an error, or a command of a guide failed."""


OPEN = set()  # the boxes and the shelf of this process, so that an interrupted run can take them down


def close_all():
    # The shelf goes last: its volume cannot be removed while a box has it.
    for one in sorted(OPEN, key=lambda one: isinstance(one, Shelf)):
        one.close()


def sweep(scope):
    """Removes what a killed run has left behind. The label says which process made a box, and those of living ones stay."""
    for kind, remove, key in (("ps -a", "rm -f -v", "ID"), ("network ls", "network rm", "ID"), ("volume ls", "volume rm", "Name")):
        for line in run("docker", *kind.split(), "--filter", f"label=scope={scope}", "--format", '{{.%s}} {{.Label "made-by"}}' % key).splitlines():
            number, _, maker = line.partition(" ")
            if maker.isdigit() and not pathlib.Path(f"/proc/{maker}").exists():
                run("docker", *remove.split(), number, check=False)


def run(*command, stdin=None, check=True, timeout=300):
    done = subprocess.run([str(part) for part in command], input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    text = done.stdout.decode(errors="replace")
    if check and done.returncode:
        raise BoxError(f"{' '.join(map(str, command[:4]))} ended with {done.returncode}: {text.strip()[-600:]}")
    return text


def newest():
    """The newest finished version of Unraid. It joins the known ones, with the checksum of what GitHub gives now."""
    tags = run("git", "ls-remote", "--tags", "https://github.com/unraid/webgui")
    version = max(re.findall(r"refs/tags/(\d\.\d+\.\d+)$", tags, re.M), key=lambda tag: [int(part) for part in tag.split(".")])
    if version not in VERSIONS:
        with urllib.request.urlopen(f"https://codeload.github.com/unraid/webgui/tar.gz/refs/tags/{version}", timeout=120) as reply:
            VERSIONS[version] = hashlib.sha256(reply.read()).hexdigest()
    return version


def build(version, scope):
    """The image of the box for one version of Unraid. Docker keeps it, so only the first time takes long and needs the internet."""
    tag = f"{scope}:unraid-{version}"
    run("docker", "build", "-q", "--label", f"scope={scope}", "--build-arg", f"UNRAID={version}", "--build-arg", f"SHA256={VERSIONS[version]}", "-t", tag, HERE, timeout=900)
    return tag


class Shelf:
    """A registry on this machine's own address, whose folder every box can read. Each image is pushed here once."""
    def __init__(self, scope, version):
        self.name, self.there, self.lock = f"{scope}-shelf-{os.getpid()}", {}, threading.Lock()
        labels = ("--label", f"scope={scope}", "--label", f"made-by={os.getpid()}")
        OPEN.add(self)
        run("docker", "volume", "create", *labels, self.name)
        run("docker", "run", "-d", "--name", self.name, *labels, "-p", "127.0.0.1::5000", "-v", f"{self.name}:/shelf", "-e", "REGISTRY_HTTP_ADDR=:5000",
            "-e", "REGISTRY_STORAGE_FILESYSTEM_ROOTDIRECTORY=/shelf", "-e", "REGISTRY_LOG_LEVEL=error", "--entrypoint", "registry",
            build(version, scope), "serve", "/etc/docker/registry/config.yml")
        self.address = run("docker", "port", self.name, "5000").splitlines()[0].strip()

    def put(self, image):
        """Returns the name of the image on the shelf."""
        number = run("docker", "image", "inspect", "-f", "{{.Id}}", image).strip()
        with self.lock:
            if number not in self.there:
                place = "image-" + number.removeprefix("sha256:")[:16]
                run("docker", "tag", image, f"{self.address}/{place}:latest")
                try:
                    run("docker", "push", "-q", f"{self.address}/{place}:latest", timeout=900)
                finally:
                    run("docker", "rmi", f"{self.address}/{place}:latest", check=False)
                self.there[number] = place
            return self.there[number]

    def close(self):
        run("docker", "rm", "-f", "-v", self.name, check=False)
        run("docker", "volume", "rm", self.name, check=False)
        OPEN.discard(self)


class Box:
    def __init__(self, version, images, scope, shelf, memory="3g", cpus="4", mounts=()):
        """`images` is what the registry inside offers: name in the form -> image on this machine. `mounts` are docker's own words for -v."""
        self.version, self.scope, self.shelf, self.name = version, scope, shelf, f"{scope}-{uuid.uuid4().hex[:8]}"
        self.labels = ("--label", f"scope={scope}", "--label", f"made-by={os.getpid()}")
        self.images, self.limits, self.mounts = images, ("--memory", memory, "--cpus", cpus), ["-v", f"{shelf.name}:/shelf:ro"] + [part for mount in mounts for part in ("-v", mount)]

    def __enter__(self):
        image = build(self.version, self.scope)
        OPEN.add(self)
        run("docker", "network", "create", "--internal", *self.labels, self.name)
        try:
            # Docker in Docker needs the rights. 192.0.2.53 answers nobody, so no name outside is ever looked up.
            run("docker", "run", "-d", "--privileged", "--name", self.name, "--hostname", "Tower", *self.labels, "--network", self.name,
                "--dns", "192.0.2.53", *self.limits, *self.mounts, image)
            self.ip = run("docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", self.name).strip()
            end = time.monotonic() + 90
            while "ready" not in self.sh("docker version >/dev/null 2>&1 && curl -sf http://127.0.0.1/v2/ >/dev/null && echo ready; true"):
                if time.monotonic() > end:
                    raise BoxError("Docker or the registry inside the box did not start:\n" + run("docker", "logs", "--tail", "20", self.name, check=False))
                time.sleep(0.3)
            self.offer(self.images)
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, _, problem, __):
        try:
            # What went wrong is often only in the log of the container inside, and that goes with the box.
            for name in self.sh("docker ps -a --format '{{.Names}}'", check=False, timeout=30).split() if problem else ():
                problem.add_note(f"The log of {name} ends with:\n" + "\n".join(self.log(name).splitlines()[-15:]))
        except Exception as second:  # the first problem is the one to tell
            problem.add_note(f"Its logs could not be read: {second}")
        finally:
            self.close()

    def close(self):
        run("docker", "rm", "-f", "-v", self.name, check=False)
        run("docker", "network", "rm", self.name, check=False)
        OPEN.discard(self)

    def sh(self, script, stdin=None, check=True, timeout=300):
        """Runs a script inside, as root on Unraid's terminal would."""
        return run("docker", "exec", "-i", self.name, "sh", "-c", script, stdin=stdin, check=check, timeout=timeout)

    def run_inside(self, command, stdin=None):
        """One program inside, without a shell."""
        return run("docker", "exec", "-i", self.name, *command, stdin=stdin)

    def types(self, line, folder="/root", user="root", timeout=300):
        """A command that a guide tells people to type. The user "owner" is an ordinary one who may use docker, with the number 1000."""
        done = run("docker", "exec", "-i", "-u", user, self.name, "sh", "-c", f"cd {shlex.quote(folder)} && {{ {line}\n}} && echo '#typed'", check=False, timeout=timeout)
        if not done.endswith("#typed\n"):
            raise Refused(f"{line!r} ended with an error: {done.strip()[-600:]}")
        return done.removesuffix("#typed\n")

    def docker(self, *args, check=True):
        return self.sh("docker " + shlex.join(map(str, args)), check=check)

    def write(self, path, text):
        self.sh(f"mkdir -p {shlex.quote(str(pathlib.PurePosixPath(path).parent))} && cat > {shlex.quote(path)}", stdin=text.encode())

    def read(self, path):
        return self.sh(f"cat {shlex.quote(path)}")

    def offer(self, images):
        """Puts images into the registry inside. The box's Docker does not have them until somebody pulls."""
        for name, image in images.items():
            place = self.shelf.put(image)
            repository, _, tag = name.partition("/")[2].partition(":")
            # The registry inside keeps its own list of names and reads the large files from the shelf. This is what a push would write.
            self.sh(f"""set -e
                from=/shelf/docker/registry/v2/repositories/{place} to=/pretend/registry/docker/registry/v2/repositories/{repository}
                mkdir -p $to/_manifests/tags
                [ -e /pretend/registry/docker/registry/v2/blobs ] || ln -s /shelf/docker/registry/v2/blobs /pretend/registry/docker/registry/v2/blobs
                cp -r $from/_layers $to/ && cp -r $from/_manifests/revisions $to/_manifests/
                rm -rf $to/_manifests/tags/{tag or 'latest'} && cp -r $from/_manifests/tags/latest $to/_manifests/tags/{tag or 'latest'}""")

    # What the owner does on Unraid's pages

    def apply(self, form, values=None, existing="", repository=""):
        """Add Container with this template: fills in the values by the names of the fields, and presses Apply. Returns the Docker command."""
        text = pathlib.Path(form).read_text()
        self.write("/pretend/form.xml", text)
        return self._press("/pretend/form.xml", values, existing, repository)

    def edit(self, name, values, repository=""):
        """Edit on a container that is there. Unraid shows its own saved copy of the form, not the newest one of the project."""
        return self._press(f"{TEMPLATES}/my-{name}.xml", values, name, repository)

    def _press(self, template, values, existing, repository):
        asked = {"template": template, "values": values or {}, "existing": existing, "repository": repository}
        self.sh("rm -f /pretend/last-command")
        said = self.sh("php /opt/pretend/apply.php", stdin=json.dumps(asked).encode(), check=False)
        if "The command finished successfully" not in said:
            raise Refused(f"Apply did not work: {said[-800:]}")
        return self.command()

    def command(self):
        """The last "docker create" or "docker run" that Unraid used, as a list of arguments."""
        return self.read("/pretend/last-command").splitlines()

    def update(self, name):
        """ "apply update" and "force update" on the Docker tab. Returns what Unraid's window says."""
        self.sh("rm -f /pretend/messages /pretend/last-command")
        self.sh(f"php {SCRIPTS}/update_container {shlex.quote(name)}", check=False)
        said = self.sh("cat /pretend/messages", check=False)
        if "The command finished successfully" not in said:
            raise Refused(f"the update did not work: {said[-800:]}")
        return said

    def php(self, code):
        """Some of Unraid's own functions, after its Docker page has been loaded."""
        start = '$docroot=$_SERVER["DOCUMENT_ROOT"]="/usr/local/emhttp";chdir($docroot);require_once "$docroot/plugins/dynamix.docker.manager/include/DockerClient.php";'
        return self.sh(f"php -r {shlex.quote(start + code)}")

    def stop(self, name):
        """The Stop button, with the time that Unraid gives. Returns the exit code: 137 means that the container was killed."""
        self.php(f'$d=new DockerClient();$d->stopContainer({json.dumps(name)});')
        running, code = self.docker("inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", name).split()
        if running != "false":
            raise Refused(f"{name} still runs after Stop")
        return int(code)

    def start(self, name):
        self.php(f'$d=new DockerClient();$d->startContainer({json.dumps(name)});')

    def web_address(self, name):
        """Where the WebUI entry in the container's menu leads."""
        return self.php(f'$t=new DockerTemplates();echo $t->getAllInfo(true)[{json.dumps(name)}]["url"];').strip()

    def log(self, name):
        return self.docker("logs", name, check=False)
