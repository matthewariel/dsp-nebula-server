# Measurements

The numbers behind the advice in the [README](../README.md). They come from the test servers of this project (a Ryzen 9 5950X and a
Ryzen 9 5900XT with Unraid, and a desktop PC for some of the backup numbers), each with the saves named there. Your server will differ.

## First start on Unraid

Everything under `/mnt/user` goes through Unraid's share layer (shfs), and the first start writes tens of thousands of small files.

- One Unraid server, `/mnt/user/...` path, appdata on the cache pool: about 23 minutes before the
  Steam window appeared.
- Our test server, writing to the pool directly (`/mnt/cache/...`): the whole first start takes about 1 minute.
  Different hardware, so not a strict comparison.
- The first server after switching to `/mnt/cache/...`: a restart took 47 s from container start to
  `Game load completed`. The game and Steam were already in place then, so that is not like-for-like either.

## Backups

- **How much a save grows by building.** One more building or belt piece is about 0.45-0.85 KB in the save. So the 1 MB that
  starts an extra backup is roughly 1,200 to 2,300 of them, and 1 % of a 500 MB save 6,000 to 11,000. While nobody builds, even
  the size of a large save hardly moves.
- **What it costs the game.** Measured with a 760 MB save and one compression thread: with 16 threads the game kept
  its 60 ticks per second while a backup ran, at `2` and at `4` (each tick took about 1 ms longer while compressing).
  With only 4 cores, which the game already kept busy, it ran about 6 % slower while a backup compressed at `2` (34.2
  to 32.0 ticks per second; 0.7 % over the whole run). At `4` each backup took about 15 times as long as
  at `2`, where most of the time is the limited reading of the save; the CPU work alone is more than 50 times as much.
  With several threads, measured on a 2 GB save that keeps the server busy all the time (median of 3 runs, nobody connected):

  | CPU threads for the container | Compression, threads | Game slower during a backup | For | Game time lost per backup |
  |---|---|---|---|---|
  | 16 | `2`, 1 thread | 3.6 % | 31 s | 1.1 s |
  | 16 | `2`, *Auto* (4) | 11 % | 11 s | 1.2 s |
  | 32 | `2`, *Auto* (8) | 5.7 % | 12 s | 0.6 s |
  | 16 | `3`, *Auto* (4) | 20 % | 20 s | 4.0 s |

  So *Auto* costs about the same in all as one thread, only shorter and a little stronger, and `3` costs the game three times as
  much for a file about 2 % smaller. A server with time to spare (60 ticks per second and idle cores) was not part of this.
- **Size:** how much smaller a backup is depends far more on the save than on the setting. Measured on five
  saves of 0.3-0.86 GB, one core of a recent desktop CPU (older or low-power CPUs take 2-3 times longer):

  | `BACKUP_COMPRESSION` | Smaller than the save | CPU time per GB of save | Memory |
  |---|---|---|---|
  | `0` off | not at all (a plain folder you can copy out) | none | - |
  | `1` fast | 35-75 % | about 2 s | about 30 MB |
  | `2` balanced (default) | 40-80 % | about 5 s | 30-60 MB |
  | `3` strong | files 2-4 % smaller than at `2` | about 15 s | up to 160 MB |
  | `4` max | 45-82 % (files 9-16 % smaller than at `2`) | 3-8 minutes | about 250 MB (one thread) |

  Big late-game saves shrink least: an 860 MB save became about 530 MB at `2`, so 12 backups of it take about
  6.5 GB. Next to a running game, a 760 MB save took about 30 s at `2` (434 MB, 51 % smaller) and about 8 minutes
  at `4` (374 MB, 58 % smaller).

  More compression threads, measured on five saves of 0.3-0.86 GB on a desktop CPU with 6 cores (12 threads), with no
  game running, so a busy server takes longer. Seconds per GB of save, and the most memory a backup used (`4` with 1
  and 2 threads on the 0.31 GB save only, which compresses well; with 4 threads also on a 0.86 GB one, the higher figures):

  | `BACKUP_COMPRESSION` | 1 thread | 2 threads | 4 threads | 8 threads |
  |---|---|---|---|---|
  | `1` | 10 s, 50 MB | 5.1 s, 90 MB | 2.7 s, 90 MB | 2.8 s, 130 MB |
  | `2` | 10 s, 50 MB | 5.2 s, 120 MB | 3.2 s, 160 MB | 3.1 s, 230 MB |
  | `3` | 21 s, 60 MB | 12 s, 230 MB | 9.6 s, 310 MB | 9.1 s, 560 MB |
  | `4` | 148 s, 140 MB | 100 s, 410 MB | 76-113 s, 710-870 MB | (4 threads) |

  Several threads make a backup about as small as one does (within 1-2 %).

  Keep `2` unless the saves are small or the server has cores to spare. `4` saves another 9-16 % of disk, but
  on a large save one backup can take longer than the hour between backups. Not measured on a 12.5 GB save; from
  the ratios above, an estimate: about 6-8 GB per backup at `2` (12 backups: about 75-95 GB), and at `4` about
  5 GB but more than 2 hours of CPU time per backup, shared by the compression threads.

  The log says at every start how many backups there are, and warns (also on the WebUI) when the kept ones
  would not fit on the disk. A backup is skipped rather than fill the disk the game saves to.

## Memory

The table is in the [README](../README.md#memory-ram). More of what was seen on the same test servers:

- The size of the save file is only a rough guide: the 2.1 GB save used less than the 860 MB one, and of two
  saves of one game the 8.7 GB one used more than the 9.8 GB one. Look at your own server once it has loaded
  your save.
- A large save fills memory fast while it loads (about 0.8 GB a second for the 12.5 GB save). That save was
  listening after 45 s, ran after about 2 minutes, and saved in 52 s when the server stopped. With a 36 GB
  limit it was ended while it loaded.
- Game speed depends on the CPU and the factory, not on memory. With fewer cores it drops: on 4 cores a 760 MB
  save that holds 60 with 16 threads ran at about 34.
- On the small saves the highest point was a short peak about 2 minutes after the start, when Steam checks for
  a client update. Steam repeats that check every few hours, and a short peak came back then too (0.2-0.35 GB,
  for a second or two). The large saves still grew slowly for several minutes after loading (about 1.5 GB in
  5 minutes for the 12.5 GB save, then flat).
- It grows while the server runs, in steps: on an idle new game about 0.4 GB in the first 2-3 hours, then
  almost flat (under 0.03 GB over the next 5 hours). One test server with an 8 GB limit and an idle new
  game was ended after about 2 days.
- One player joining a new game added very little (about 0.02 GB). Joins on big saves were not measured.
- Your Docker tab may show more than this table: file cache that the system can free. With the 8-12 GB saves
  that was 10-16 GB more.
- The small saves were measured over up to 7 hours, the saves of 2 GB and more over 10 minutes each. If the
  server runs for weeks with a limit, check its memory now and then, or restart it now and then (it saves when
  it stops).

## CPU cores

Too few cores make a big factory slow, so keep at least 4 if you can. In our tests on a 16-core Ryzen 9 5900XT, a very
large save ran half as fast on 2 cores as on 8, and a fifth slower on 4 than on 8. A medium one lost about 30% on 2 cores
and 8% on 4. More than 6 to 8 cores helped little: all 16 instead of 8 made the very large save 3% faster and the medium
one 3% slower, for 50-80% more CPU use.

More cores do not help when other things use them: on a second PC, the medium save ran 8% slower on all 16 cores, some of
them also used by other servers, than on 8 cores of its own.
