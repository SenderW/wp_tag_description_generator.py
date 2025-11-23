# wp_tag_description_generator.py

This repository contains a Python script that generates structured descriptions for WordPress tags
and can also suggest Yoast style SEO fields for each tag, using a chat based language model.

The script only adds a description if the current description field is empty. It keeps existing
content unchanged and can optionally update Yoast meta fields for tags that already have a
description.

## Features

- Works with the WordPress REST API (tags endpoint)
- Generates HTML descriptions with a fixed structure:
  - One introductory `<p>`
  - Exactly three sections
  - Each section with one `<h2>` and two `<p>` elements
- Can request suggested Yoast style SEO fields:
  - `focus_keyphrase`
  - `title` (max 60 characters)
  - `meta_desc` (max 150 characters)
- Optional automatic mode to save all changes without manual confirmation
- Color coded log output in the terminal

## Requirements

- Python 3.9 or newer
- A WordPress site with REST API access and permission to update tags
- A chat completion API that follows the OpenAI Chat Completions format
  (for example DeepSeek or an OpenAI compatible service)
- The `requests` library

Install Python dependencies with:

```bash
pip install -r requirements.txt
