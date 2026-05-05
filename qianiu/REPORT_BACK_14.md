# ChatGPT-On-CS 项目侦察 (Round 14)

## A. 步骤 1 - clone 状态
- 仓库大小: 3.75 MB
- clone 是否成功: 是
- 顶层目录结构:
```text
Name                 Mode   Length
----                 ----   ------
.erb                 d-----
.git                 d--h--
.vscode              d-----
assets               d-----
docs                 d-----
release              d-----
src                  d-----
tests                d-----
.editorconfig        -a---- 188
.env                 -a---- 95
.eslintignore        -a---- 472
.eslintrc.js         -a---- 1814
.gitattributes       -a---- 188
.gitignore           -a---- 444
electron-builder.yml -a---- 743
LICENSE              -a---- 33950
package.json         -a---- 8002
pnpm-lock.yaml       -a---- 549798
README.md            -a---- 8916
README_EN.md         -a---- 8272
removeLocales.js     -a---- 531
tsconfig.json        -a---- 600
```

## B. 步骤 2 - 千牛相关文件清单
```text
=== Qianniu related files ===
(no matches)
```

## C. 步骤 3 - UIA/RPA/OCR 相关文件
```text
=== UIA / RPA / OCR related files ===
(no matches by keyword scan)
```

## D. 步骤 4 - README + docs
```text
Path                                                                                     KB
----                                                                                     --
\README.md                                                                               8.7
\README_EN.md                                                                            8.1
\src\main\gptproxy\README.md                                                             0
```

## E. 步骤 5 - 入口/清单文件
```text
Path
----
\electron-builder.yml
\package.json
\tsconfig.json
\.erb\scripts\electron-builder-debug.js
\release\app\package.json
```

## F. 异常 / 错误
- 无 clone 错误（主仓库地址可直连）。
- 按关键词扫描结果看，`ChatGPT-On-CS` 当前仓库中未命中显式“千牛/aliwangwang”适配代码，也未命中 UIA/OCR 关键词。

## G. 等待 Claude

## H. 备用项目结构
```text
AI-Customer-Service
  README.md

ChatGPT-On-CS
  .erb
  .vscode
  assets
  docs
  release
  src
  tests
  .editorconfig
  .env
  .eslintignore
  .eslintrc.js
  .gitattributes
  .gitignore
  electron-builder.yml
  LICENSE
  package.json
  pnpm-lock.yaml
  README.md
  README_EN.md
  removeLocales.js
  tsconfig.json

Customer-Agent
  Agent
  bridge
  Channel
  core
  database
  icon
  Message
  scripts
  ui
  utils
  .gitignore
  .python-version
  app.py
  config.py
  pyproject.toml
  README.md
  uv.lock
```
