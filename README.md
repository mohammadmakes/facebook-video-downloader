<div align="center">

# Facebook and Instagram Downloader

A free Windows app that saves public Facebook and Instagram videos and Reels as MP4 or MP3.

[![Latest version](https://img.shields.io/github/v/release/mohammadmakes/facebook-video-downloader?label=version&color=0866ff)](../../releases/latest)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20and%2011-0866ff)

**[Download for Windows](https://github.com/mohammadmakes/facebook-video-downloader/releases/latest/download/FacebookVideoDownloader-setup.exe)**

<img src="docs/images/main.png" width="860" alt="The app with a link on the left, and on the right a found video, its qualities and a download at 64 percent">

</div>

## What you can do with it

- **Save videos and Reels.** Paste a link and pick a size. The app lists every quality the site has for that video.
- **Save only the sound.** Turn any video into an MP3 at 192 kbps.
- **Keep the original quality.** MP4 files are saved without re-encoding.
- **Work with any public link.** Facebook videos, Reels, Watch, public posts, `fb.watch` and Share links. Instagram Reels, video posts and Share links.
- **Skip the pasting.** Copy a Facebook or Instagram link, come back to the app, and it finds the video by itself.
- **Close the window and carry on.** The app stays beside the clock, finishes your downloads and tells you when they are saved.
- **Find your files again.** A list of everything you saved, with a button that shows each file in its folder.
- **Set it up your way.** Choose the save folder, your usual quality, and whether the app starts with Windows.
- **Stay up to date.** New versions show up in the app and install when you select **Update now**.

## Preview

| Downloads | Settings |
|---|---|
| <img src="docs/images/downloads.png" alt="The list of saved videos, each with a Show in folder button"> | <img src="docs/images/settings.png" alt="Settings for the save folder, quality, copied links, the background and updates"> |

The videos in these pictures are samples. The pictures show the app under its earlier name, Facebook Video Downloader.

## Install

1. [Download the setup file](https://github.com/mohammadmakes/facebook-video-downloader/releases/latest/download/FacebookVideoDownloader-setup.exe) and open it.
2. If Windows shows "Windows protected your PC", select **More info**, then **Run anyway**. The message appears because the app has no paid signing certificate.
3. Select **Install**. No administrator password is needed.

It needs 64-bit Windows 10 or 11 and about 160 MB of space. To remove it, open **Settings > Apps** in Windows. Your saved videos stay.

## Use

1. On Facebook or Instagram, open **Share** on a public video or Reel and choose **Copy link**.
2. In the app, select **Paste**, then **Find video**.
3. Pick a quality and select **Download**.

**Which quality?** The size marked **Opens everywhere** suits editing software, phones and TVs. **Newer players only** means the site stored that size as VP9 or AV1, which VLC and Chrome play.

**To quit the app,** right-click its icon beside the clock and choose **Quit**.

## What it can't save

Private accounts and videos, friends-only posts, closed groups, Stories, and live videos that are still running. The app never asks for your Facebook or Instagram login and never reads it from your browser.

## Privacy

There is no account, no advertising and no tracking. The app connects to:

| Where | Why |
|---|---|
| Facebook, Instagram | To find and save the video you ask for |
| GitHub | To look for a new version of the app |
| PyPI | To update the download engine, once a day |

Your list of saved videos and your settings stay on your PC. If **Use a copied link by itself** is on, the app looks at what you copied when you return to it, and uses it only if it is a Facebook or Instagram link. You can turn this off in Settings.

## Something doesn't work?

- **It worked before and now it doesn't.** Facebook and Instagram change their pages often. Quit the app and open it again so its engine can update.
- **"This video can't be seen without a login".** The video isn't public. Open its link in an incognito window to check.
- **"Too many visits without a login".** Instagram limits how much can be opened without a login. Wait a while and try again.
- **Anything else.** [Open an issue](../../issues) and describe what happened. The app's log is in `%LOCALAPPDATA%\FacebookVideoDownloader`. Links you searched for can appear in it, so read it before you share it.

## For developers

The page is HTML and JavaScript, the downloader is Python with [yt-dlp](https://github.com/yt-dlp/yt-dlp), and the window is a small Go program that uses WebView2.

| Path | What it holds |
|---|---|
| `app/templates/index.html` | The interface |
| `app/app.py` | Finding and downloading videos |
| `app/desk.py` | Settings, saved list and notifications |
| `app/engine.py`, `app/updater.py` | Updates of the engine and the app |
| `windows/` | The window, the icon beside the clock, the setup file and the build |

Every push to `main` is built, installed and tried on Windows by GitHub Actions, and published only if that works. See [docs/RELEASING.md](docs/RELEASING.md).

## Credits

Built with [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [Python](https://www.python.org), [Flask](https://flask.palletsprojects.com), [curl_cffi](https://github.com/lexiforest/curl_cffi) and [go-webview2](https://github.com/jchv/go-webview2). Their licences are listed in [windows/LICENSES.txt](windows/LICENSES.txt).

## Please note

This is an independent tool. It is not affiliated with, endorsed by or sponsored by Facebook, Instagram or Meta. Download only videos you own or have permission to save, and respect the rights of the people who made them.
