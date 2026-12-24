# Configuration

There is nothing to configure first: the setup wizard writes `config.yaml`, and
**Admin → Settings** changes most of it afterwards, keeping the comments.

Three places supply a setting, and they win in this order:

1. **Environment variables.** `APP_` and a double underscore between levels, so
   `auth.rate_limit.max_attempts` is `APP_AUTH__RATE_LIMIT__MAX_ATTEMPTS`. This is
   how a secret arrives without being written down.
2. **`config.yaml`**, at `/config/config.yaml` in the container. `APP_CONFIG_FILE`
   names another.
3. **The defaults.**

A setting nobody recognises stops the app at startup, so a typo is loud. It also
means the configuration and the version are a pair: a file written for a newer
version is refused by an older one.

If the file is read-only (a Kubernetes ConfigMap, say), the settings page shows
the values and cannot save them, and says so.

## Every setting

The file as it ships. A line that is commented out shows its default.

```yaml
[[ config ]]
```
