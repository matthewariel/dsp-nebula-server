# The app icon

`icon.png` (256x256) is the icon Unraid and Community Apps show for this container, loaded from this repository's
`main` branch by the template and `ca_profile.xml`.

It was made by Matthew Ariel with Google's Nano Banana image model (December 2026) from a written description:
a star half-wrapped in a Dyson sphere of hexagonal panels, with three linked dots on a ring for the players. It is
original artwork in the spirit of Dyson Sphere Program; it does not use the game's logo, art or interface.
The 1.0 and 1.1.0 releases used a simpler icon drawn by a script (`scripts/make-icon.py`, removed).

Colour versions for other kinds of containers (dev builds, the test lab) are in `icons/`, with what each
colour means in `icons/README.md`. `icon.png` is the same picture as `icons/dsp-nebula-blue-release.png`.

To change it: replace `icon.png` with a square PNG, 256x256, under 200 KB (`tests/test-repo.sh` checks this).
