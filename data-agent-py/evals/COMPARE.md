# 对比 eval-v1、eval-v2 和 eval-v3

在上次跑过 200 题的那台 Windows 电脑上，用真实模型依次评测这三个分支，再对比匹配次数，看每一步改动的效果。命令都在 PowerShell 里运行，从头到尾用同一个窗口。

- `eval-v1`：修复缺陷，固定模型温度，评测轨迹里保存模型的原始回复。
- `eval-v2`：在 `eval-v1` 上改了规划提示词，直接提问只用一条 SQL，只返回问到的列。
- `eval-v3`：在 `eval-v2` 上加了两样，选表时不漏掉需要的表，提示词里带上整理好的字段说明和真实取值。

## 1. 开跑前

1. 启动 Docker Desktop，在项目根目录运行下面的命令。数据库和 Python 沙箱都要用 Docker。

   ```powershell
   docker compose up -d
   ```

2. 激活上次跑 200 题的那个 Python 环境，下面命令里的 `python` 都指它。`.env` 也用上次那份。三版跑完之前都不要换：数据库指纹里带着 SQLite 的版本号，换了环境，对比时会把所有题都标成 `inputs_changed`。
3. 不要重新导入知识库（`scripts.ingest_bird`）。它会清空原库，开跑前的核验就通不过。三个分支都用现有的数据，切过去就能跑，也不用重建评测库。
4. 每版大约 27 分钟、0.13 美元，这是按上次用量估算的。第三版的提示词更长，费用会高一些。跑的时候别让电脑睡眠。

## 2. 评测 eval-v1

1. 在项目根目录检查有没有本地改动。如果列出了改动过的文件，先按[常见情况](#常见情况)处理，否则它们可能跟着切换过去，混进评测。

   ```powershell
   git status
   ```

2. 获取最新的分支。

   ```powershell
   git fetch origin
   ```

3. 切换到第一版。

   ```powershell
   git switch eval-v1
   ```

4. 进入后端目录，后面的命令都在这里运行。

   ```powershell
   cd data-agent-py
   ```

5. 先试 10 题。程序会先核验数据库，然后每做完一题打印一行，例如 `bird_13-1 completed match`。中间是 `completed` 就说明这题跑通了，对错先不用管。

   ```powershell
   python -m evals run --mode live --dataset bird --split dev --limit 10 --workers 3 --timeout 180 --clean-knowledge --allow-paid
   ```

6. 没问题再跑完整的 200 题。

   ```powershell
   python -m evals run --mode live --dataset bird --split dev --limit 200 --workers 3 --timeout 180 --clean-knowledge --allow-paid
   ```

   最后一行打印的是结果文件夹的路径，末尾的文件夹名就是第一版的编号，形如 `20261227T031500Z-1a2b3c4d`。把它记下来。试跑的编号不用记。

## 3. 评测 eval-v2

**必须等第一版的 200 题全部跑完，才能切换分支。** 每道题都单独开一个进程、重新读代码，中途切换会把两版混在一起。

1. 切换到第二版。

   ```powershell
   git switch eval-v2
   ```

2. 跑同样的 200 题，记下第二版的编号。

   ```powershell
   python -m evals run --mode live --dataset bird --split dev --limit 200 --workers 3 --timeout 180 --clean-knowledge --allow-paid
   ```

## 4. 评测 eval-v3

**同样必须等第二版的 200 题全部跑完，才能切换分支。**

1. 切换到第三版。

   ```powershell
   git switch eval-v3
   ```

2. 跑同样的 200 题，记下第三版的编号。

   ```powershell
   python -m evals run --mode live --dataset bird --split dev --limit 200 --workers 3 --timeout 180 --clean-knowledge --allow-paid
   ```

## 5. 对比

把命令里的中文占位符换成记下的编号。前一版写在 `--base`，后一版写在 `--candidate`。

1. 第一版对第二版，看改规划提示词的效果。

   ```powershell
   python -m evals compare --base 第一版编号 --candidate 第二版编号
   ```

2. 第二版对第三版，看改选表、加字段说明的效果。

   ```powershell
   python -m evals compare --base 第二版编号 --candidate 第三版编号
   ```

每次的结果都在后一版文件夹的 `compare-*/comparison.md` 里，命令会打印这个文件夹的路径。开头的「输入一致的 200 次里，匹配 … → … 次」是主要看的数字，箭头前是前一版，箭头后是后一版。下面的表格逐题列出变化，`improvement` 是后一版改对了，`regression` 是后一版改错了。

也可以拿上次的 `20261224T095457Z-c5dabd34` 和第一版比。上次那轮混用了两个接口，只能粗略参考。

```powershell
python -m evals compare --base 20261224T095457Z-c5dabd34 --candidate 第一版编号
```

## 6. 打包结果

`evals/runs` 已被 git 忽略，结果不会进 GitHub。要在别的电脑上分析，就把三版的文件夹打包拷过去。

```powershell
Compress-Archive -Path evals\runs\第一版编号, evals\runs\第二版编号, evals\runs\第三版编号 -DestinationPath evals\runs\eval-v1-v2-v3.zip
```

压缩包里有模型的原始回复和查询结果，不要公开。

## 常见情况

- **有本地改动，或者 `git switch` 因此不让切换**：用 `git status` 看是哪些文件，然后提交，或者用 `git stash -u` 存起来，评测完切回原来的分支再用 `git stash pop` 取回。不要强制切换，改动会丢。
- **`git switch` 提示 `invalid reference`**：本地还没有这个分支，先运行 `git fetch origin` 再切换。
- **试跑的题都不是 `completed`**：打开其中一题文件夹里的 `worker.log` 看原因，解决后再跑 200 题。
- **个别题崩溃或超时**：不影响其他题，整轮照常跑完。这些题在对比表里标成 `unscored`，出问题的那一版算没匹配。具体状态看各版文件夹里的 `report.md`。
- **中途断了**：不能续跑，这一版要从头重跑。断掉的那个文件夹没有 `report.json`，不能拿来对比。
- **对比表里全部是 `inputs_changed`**：多半是换过 Python 环境。换回原来的环境，把用错环境的那一版重跑。
