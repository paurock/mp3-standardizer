# How to install and start

## Download

1. Click **Download** next to the program you need. Not sure which one? If your music is in Mixxx, take **MP3 Standardizer**. If not, take **MP3 Renamer**.
2. Open your Downloads folder and double-click the file. There is nothing to install: the program opens right away.
3. Windows may show a blue warning window. Click **More info**, then **Run anyway**. This happens with free programs that have no paid signature.

## Make a copy

The program does not keep old versions of files, so make one copy yourself.

1. Close Mixxx.
2. Press Win + R on the keyboard, paste `%LOCALAPPDATA%\Mixxx` and press Enter. A folder opens.
3. Copy the file `mixxxdb.sqlite` from it to any other place. It holds all your cues and playlists.
4. For the first try, take a small folder of music, not the whole collection.

## Tidy up your music

These are the steps for MP3 Standardizer.

1. Click **Choose files or folder…**. To take a whole folder, open it, select nothing and click **Select**.
2. Click **Next**. Uncheck the tracks you do not want to change and click **Next** again.
3. Click **Standardize and update the database** and wait. Do not open Mixxx while the program is working.
4. If two files should get the same name, the program asks which one to keep. Not sure? Click **Keep both files**. To let the program choose, tick “more Mixxx cues” and “higher bitrate” on the first step. The other file is then deleted for good.
5. When you see **All done!**, open Mixxx. That is all. To keep lists of the changes, click **Save the renaming report…** and **Save the database report…**.

MP3 Renamer is even simpler: choose a folder and click **Standardize**. To see the result first, tick **Preview only**.

## If something goes wrong

- **You need to stop.** Click **Stop after the current file**. Next time the program offers to continue from the same place.
- **The power went out, or the program crashed or froze.** Your music and the database are fine. Close a frozen program in the Task Manager (Ctrl + Shift + Esc). Start it again and click **Continue**. Open Mixxx only after that.
- **You want to find tracks of low quality.** Start **MP3 Quality Checker**, click **Find**, then **Save as a web page…**. On the page choose where to search and click the tracks.
- **Mixxx does not see the tracks.** Close Mixxx, start **Mixxx DB Doctor**, wait for the check to end and click **Heal**.
- **You want the old database back.** Close Mixxx and put your copy of `mixxxdb.sqlite` back into the same folder. The names of the music files will not change back.
- **Nothing helped.** [Write to us](https://paurock.github.io/mp3-standardizer/?lang=en#feedback).
