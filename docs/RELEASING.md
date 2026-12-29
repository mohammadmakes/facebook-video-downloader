# Releasing a new version

1. Change the code.
2. Write what is new in `windows/news.txt`. People see this text in the app's update notice.
3. Run `publish.bat`, or push to `main`.

GitHub Actions builds the setup file, installs it on Windows, checks that the app starts, closes to the clock, comes back and quits, and then publishes the release. If any step fails, nothing is published. Installed apps look for a new version when they start and every three hours.

The version number is the `VERSION` file plus the build number, for example 1.2.8. Changes to `.md` files alone don't make a new version. To push something else without a release, put `[skip ci]` in the commit message.

## Security

`publish.bat` checks these settings on every run and sends nothing if a required one is missing:

- Only the owner can push to `main`, and its history can't be deleted or rewritten.
- Published versions and their setup files can't be changed or replaced.
- Pull requests from other people never run a build or make a release.
- GitHub's own actions are the only ones allowed, pinned to exact commits.
- GitHub blocks pushes that contain known kinds of passwords and tokens.

The app looks for updates by the repository's permanent number, not its name, and installs a setup file only if its SHA-256 matches the one GitHub gives.

## Keep in mind

- Keep two-factor authentication on. Anyone who can push here can send an update to every installed app.
- Don't add collaborators you don't fully trust, and never share a token.
- Keep the repository public. Installed apps can't see updates in a private one.
- Don't rename `.github/workflows/release.yml`. The version number counts its runs.
