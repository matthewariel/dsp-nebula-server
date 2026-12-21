# dsp-nebula icon colours

One icon, one shape. The colour of the ring and its three "player" dots says what kind of dsp-nebula container
it is, so they can be told apart at a glance in the Docker tab. All are 256x256 PNGs with transparent rounded
corners, made from Matthew's Nano Banana artwork (see ../ICON.md).

| File | Ring colour | For |
|---|---|---|
| `dsp-nebula-blue-release.png` | blue | The public release (`:latest`, version tags). Same as `../icon.png`, the one the template and Community Apps use. |
| `dsp-nebula-gold-dev.png` | gold | Development builds (`:dev`, `:dev-<commit>`): the newest code and release candidates, for testing. |
| `dsp-nebula-red-lab.png` | red | The private test lab's containers (dsp-lab benchmarks and test runs). |
| `dsp-nebula-green-pr-research.png` | green | Lab containers testing a fix, a pull request, a forked build, or researching an issue. |

Kept free for later: white or silver for release candidates (`rc` tags), purple for pull request or fork builds
(if green ever needs to mean something else), grey for retired test containers.

Red and green look alike to people with red-green colour blindness; that's fine while only Matthew sees the lab
ones, but use purple for anything users will see next to red.

To give an Unraid container one of these: Docker tab > the container > *Edit* > *Advanced view* > *Icon URL*, and
paste the raw link, e.g.
`https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/assets/icons/dsp-nebula-gold-dev.png`
Containers made without a template (like the lab's) take it from the Docker label `net.unraid.docker.icon`.
