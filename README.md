# setup-komodo

Install an exact licensed Komodo release on a Linux x86-64 GitHub Actions runner. Subsequent steps can invoke both `komodo` and `komodoc`. The action uses the runner’s Python 3 standard library and Bash and has no package installation step.

Register the **consuming job** with your Elide Cloud operator. The workload binding must match the repository and owner IDs, protected environment, ref, workflow ref and subject, and grant `komodo:download` on a machine principal belonging to the licensed Cloud organization. Supported triggers are push, schedule and workflow dispatch.

```yaml
jobs:
  build:
    runs-on: ubuntu-latest
    environment: komodo-ci
    permissions:
      id-token: write
    steps:
      - name: Set up Komodo
        uses: komodo-vm/setup-komodo@v1
        with:
          version: '0.2.1'
          channel: dev
          variant: default

      - name: Check the toolchain
        run: |
          command -v komodo
          command -v komodoc
```

Replace the example version and environment with the values for your job. Version is required. Channel defaults to `dev` and is reserved for future use. Variant defaults to `default`. Use `substrate` to request a separately published archive for that version.

Each invocation obtains a GitHub ID token and exchanges it for an Elide Cloud download grant. Verified archives are cached by SHA-256 under `RUNNER_TEMP` for the job. Even a cache hit requires a fresh grant and checksum verification. Credentials stay in the installer process. Use an isolated runner for jobs with licensed software access.
