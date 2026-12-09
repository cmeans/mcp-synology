<!-- Sent before LOCAL PATHS when a tool that reads or writes local files is enabled (#169).
  Template variables: {platform}, {home_dir}. -->
LOCAL MACHINE:
This MCP server runs on the user's {platform} machine.
Home directory: {home_dir}
Local paths in tool calls refer to this machine's local filesystem.
A local path shown in quotes (in a reply, these instructions or a tool's description) is
quoted to show its exact characters: pass what's inside the quotes, each escape (\t, \u200b, \\)
standing for the one character it names.
Part of a downloaded file's name came from the NAS: to use a local path in a shell command,
quote it so nothing in it runs (these shell rules aren't a path's quotes). In bash, zsh or
another POSIX shell put it in single quotes, writing each ' in it as the four characters '\''
(inside double quotes $(...) and backticks still run); in PowerShell, single quotes, with
each single quote mark in it (' ‘ ’ ‚ ‛) doubled, passed as -LiteralPath (with -Path,
[ ] and * are wildcards); in Windows cmd, double quotes (a % in the path still expands).
