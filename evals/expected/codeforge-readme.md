# CodeForge

**CodeForge** is a static site generator written in Python. It reads a
directory of Markdown files with YAML front matter and writes a folder of
plain HTML, CSS and images that you can host anywhere — no runtime, no
database, no build server.

## Overview

**CodeForge** is a static site generator written in Python. It reads a
directory of Markdown files with YAML front matter and writes a folder of
plain HTML, CSS and images that you can host anywhere — no runtime, no
database, no build server.

It is aimed at documentation sites, project pages and small blogs where
the content changes often and the hosting should not.

A build turns this:

```
content/
  index.md
  guides/getting-started.md
  assets/logo.svg
```

into this:

```
public/
  index.html
  guides/getting-started.html
  assets/logo.svg
```

There is nothing to run on the server afterwards. The output is a folder
of files, and you can serve it with any web server, object store or CDN.

## Installation

```bash
pip install codeforge
```

Python 3.9 or newer is required. The only dependency is `PyYAML` for
front matter parsing, and it is installed automatically.

## Quick Start

Create a folder with an `index.md` inside it, then build it:

```bash
codeforge build ./content --output ./public
```

That command reads every `.md` file under `./content`, renders it to
HTML, copies any static assets it finds, and writes the result to
`./public`. Open `./public/index.html` in a browser and you have a site.

Serve it locally with live reload while you write:

```bash
codeforge serve ./content --output ./public
```

A minimal source file looks like this:

```markdown
---
title: Getting started
order: 1
---

Your content goes here.
```

## Configuration

Every option can be set in a `codeforge.yml` file in the root of the
content directory, or overridden on the command line.

| Option | Default | What it does |
| --- | --- | --- |
| `title` | directory name | Site title, used in the header and page titles |
| `base_url` | `/` | Path prefix when the site is served from a subdirectory |
| `theme` | `default` | Which built-in theme to use |
| `nav` | `[]` | Ordered list of pages for the navigation bar |
| `exclude` | `[]` | Glob patterns to skip |
| `pretty_urls` | `false` | Write `about/index.html` instead of `about.html` |

Command line flags win over the config file:

```bash
codeforge build ./content --output ./public --base-url /docs/
```

## Troubleshooting

**"No input files found"** — the content directory is empty, or the
path is wrong. CodeForge looks for `.md` files; a directory containing
only images will produce this error.

**Pages appear in the wrong order** — set the `order` key in the front
matter of each file. Files without an `order` sort alphabetically by
title, which is often not what you want for a step-by-step guide.

**Images are missing from the output** — static files are only copied
from an `assets` folder inside the content directory, and only if they
are referenced from a Markdown file. A file nobody links to is not
copied.

**The site works locally but 404s on the server** — the site was built
with the wrong `base_url`. If the site is served from `/docs/`, rebuild
with `--base-url /docs/` or set it in `codeforge.yml`.

**A page renders but its front matter is ignored** — the front matter
block must be the very first thing in the file, with `---` on its own
line, and no blank line or comment above it.
