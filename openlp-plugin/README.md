# ReChorder plugin for OpenLP

Downloads the songs from ReChorder into OpenLP's song library, keeps them up to date, and adds sets to the service. It's
been tested with OpenLP 3.1.7 and 3.1.8.

## Installation

The easiest way is to download it from ReChorder, as it's then already set up with the right address. Go to the share tab on
the list of songs and choose *Get the OpenLP plugin*, which has instructions. You can send people a link to that page
(`/openlp-plugin`), and they don't need to log in. ReChorder makes the download from the `rechorder` folder here, so this
whole repo needs to be on the server, not just the website's folder.

To install it from here instead:

1. Copy the `rechorder` folder that's next to this file into `contrib/plugins` in OpenLP's data folder. You'll probably
   need to create `contrib` and `plugins`. The data folder is normally:

   | | |
   |---|---|
   | Linux (Flatpak) | `~/.var/app/org.openlp.OpenLP/data/openlp` |
   | Linux (other) | `~/.local/share/openlp` |
   | Windows | `%APPDATA%\openlp\data` |
   | macOS | `~/Library/Application Support/openlp/Data` |

   Use this folder even if you've changed where OpenLP keeps its data, as it only looks for plugins here.
2. Restart OpenLP.
3. Go to the ReChorder page in OpenLP's settings, enter the address of ReChorder's home page, and press *Download Songs*.

After that, you can also use *Download Songs from ReChorder* in the Tools menu.

To update the plugin, replace the folder and restart OpenLP. ReChorder needs to be up to date as well.

## Adding a set to the service

Use *Add Set from ReChorder to Service* in the Tools menu, and choose a set. Its songs are added to the end of the
current service, in the same order. Any that are new or have changed are downloaded first, so you don't need to do that
separately.

- Only public sets are listed, as the plugin doesn't log in to ReChorder.
- Text items aren't added, and neither are songs without any words. It tells you if there are any of those songs.
- Adding the same set again adds all of its songs again, rather than updating the ones that are already there.

## What downloading does

- New songs are added, and songs that have changed in ReChorder are updated. They're still the same songs in OpenLP, so
  they keep their theme, topics, song books, copyright, CCLI number and audio.
- If you've changed the words, title or authors of one of these songs in OpenLP, your changes are kept until the song
  changes in ReChorder, and then they're replaced.
- Songs that didn't come from ReChorder are never changed. If you already had your own copy of a song, you'll have both.
- Songs that are deleted from ReChorder stay in OpenLP. Songs that are deleted from OpenLP come back.
- Songs without any words, such as instrumentals, are left out.
- Songs that are already in the open service don't change until you add them again.

The songs have an alternate title like `From ReChorder 123 2241a75b`, which is the song's ID in ReChorder and a code for
that version of it. **Don't change this**, as it's how the plugin recognises the song. If you want to keep your own
version of a song, clone it and remove the alternate title from the clone.

Service files from ReChorder use the same alternate titles, so opening one uses the downloaded songs. If a song has
changed since you last downloaded them, OpenLP adds a second copy of it, so download the songs before opening the file.

The IDs are only unique within one ReChorder. Don't download from two different ones into the same library.

## Tests

These need OpenLP's code. To use the one in the Flatpak:

```bash
flatpak run --env=QT_QPA_PLATFORM=offscreen --command=python3 org.openlp.OpenLP "$PWD/tests/test_sync.py"
```

They use a temporary song library, not your real one.
