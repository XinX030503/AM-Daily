# AM-Daily iPhone shortcut

The [signed shortcut](AM-Daily-Refresh.shortcut) is generated from [the Python source](../scripts/build_ios_shortcut.py). The import questions contain only a placeholder repository and a sample branch. The runtime token prompt has no default value.

To rebuild it, run these commands on a Mac signed into iCloud. The signing command uses Apple's **Anyone** mode. Use an unsigned file generated from the public source, and keep credentials out of the file.

```sh
python3 scripts/build_ios_shortcut.py /tmp/am-daily-unsigned.shortcut
/usr/bin/shortcuts sign --mode anyone --input /tmp/am-daily-unsigned.shortcut --output shortcuts/AM-Daily-Refresh.shortcut
```

The signed archive may differ across builds. [The shortcut tests](../tests/test_ios_shortcut.py) check the generated action structure and configuration.
