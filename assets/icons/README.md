# dsp-nebula icon colours

One icon, one shape. The colour says what kind of dsp-nebula container it is, so they can be told apart at a glance
in the Docker tab: the star, the ring and its three "player" dots carry it, and the shell stays blue. Two differ:
the release keeps the original picture (orange star, thin blue ring), and the dev icon is gold all over. All are
256x256 PNGs with transparent rounded corners, made from Matthew's Nano Banana artwork (see ../ICON.md).

| File | Colour | For |
|---|---|---|
| `dsp-nebula-blue-release.png` | blue | The public release (`:latest`, version tags). Same as `../icon.png`, the one the template and Community Apps use. |
| `dsp-nebula-gold-dev.png` | gold, the shell too | Development builds (`:dev`, `:dev-<commit>`): the newest code and release candidates, for testing. |
| `dsp-nebula-white-lab.png` | white | The private test lab's containers (dsp-lab benchmarks and test runs). |
| `dsp-nebula-magenta-pr-research.png` | magenta | Lab containers testing a fix, a pull request, a forked build, or researching an issue. |
| `dsp-nebula-red-reserved.png` | red | Reserved: made and ready, not used yet. |
| `dsp-nebula-green-reserved.png` | green | Reserved: made and ready, not used yet. |

Kept free for later: red and green (made, in this folder), silver for release candidates (`rc` tags), grey for
retired test containers.

Magenta replaced green for pull request and research containers because red and green look alike to people with
red-green colour blindness, and Unraid already uses green and red for started and stopped. If red or green gets a
job, give it one where the two never sit side by side.

To give an Unraid container one of these: Docker tab > the container > *Edit* > *Advanced view* > *Icon URL*, and
paste the raw link, e.g.
`https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/assets/icons/dsp-nebula-gold-dev.png`
Containers made without a template (like the lab's) take it from the Docker label `net.unraid.docker.icon`.
