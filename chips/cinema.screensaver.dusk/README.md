# Dusk

A screensaver chip (`cinema.screensaver/1`): the day, the date and a large clock over hills that drift by. The sky, the disc
(sun, then moon) and the stars follow the time of day; the line along the bottom is how much of the day has passed.

Everything moves a little, so no screen keeps a mark of it. With "Reduce motion" it is a still picture drawn once a minute.
It loads and sends nothing.

## Checklist

- [x] **Host only.** It draws into `host.root` and uses `host.now`, `host.still` and `host.signal`.
- [x] **Nothing stands still for hours.** Hills and disc move always, the words each minute, the line fades.
- [x] **Light work.** One canvas, at most 30 drawings a second.
