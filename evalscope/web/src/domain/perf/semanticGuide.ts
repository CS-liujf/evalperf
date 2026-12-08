/**
 * Markdown documentation rendered via Vditor inside the `Expected (Semantic + Path)`
 * column header popover in `InlineAccuracyCard.vue`.
 */
export const SEMANTIC_PATH_GUIDE_MD = `
**Semantic + Path** 与 **Raw IoU** 检查的是**完全相同的全部轮次与全部命令**，区别在于从命令中抽取的特征粒度不同：

- **第一行（圆角胶囊标签）— 语义动作类**：先过滤 \`| head\`、\`| tail\`、\`| sort\`、\`| tee\` 等纯输出格式化管道尾缀，再将等价命令归为以下 **6 类**（非 \`bash\` 结构化工具直接记为 \`tool:<name>\`）：

| 动作类 | 含义 | 典型命令 |
| --- | --- | --- |
| \`inspect\` | 查看 / 搜索代码或目录 | \`cat\`（无重定向）、\`sed -n\`、\`grep\` / \`rg\`、\`find\`、\`ls\`、\`head\` / \`tail\`、\`awk\` |
| \`edit\` | 修改 / 写入 / 创建文件 | \`sed -i\`、\`cat >\`、\`patch\` / \`apply_patch\`、\`python\` 写文件、\`cp\` / \`mv\` / \`rm\` / \`mkdir\` |
| \`exec\` | 运行代码或测试 | \`pytest\`、\`python\` / \`python3\`、\`node\`、\`go\`、\`cargo\`、\`make\`、\`bash\` / \`sh\` |
| \`env\` | 安装依赖 / 环境配置 | \`pip\` / \`uv\`、\`conda\` / \`poetry\`、\`npm\` / \`pnpm\` / \`yarn\`、\`apt\` |
| \`vcs_read\` | 版本控制只读查询 | \`git diff\`、\`git log\`、\`git status\`、\`git show\`、\`git blame\` |
| \`vcs_write\` | 版本控制状态变更 | \`git checkout\`、\`git apply\`、\`git reset\`、\`git add\` / \`git commit\` |

- **第二行（虚线方框）— 目标仓库路径**：提取命令涉及的仓库相对路径（忽略 \`/tmp/\` 临时脚本与 \`/dev/\`）。如果某条命令本身不涉及路径（如 \`pip install -e .\`），第二行为空但**仍正常参与计分**。

**联合计分规则**

- 存在仓库路径时：\`Score = 0.6 × Action IoU + 0.4 × Path Sim\`（路径精确命中记 \`1.0\`，父目录包含如 \`src\` ↔ \`src/flask/blueprints.py\` 记 \`0.5\`）；
- 双方均无仓库路径时：\`Score = Action IoU\`；
- 色标含义：**绿** = 命中，**橙** = 参考漏检或路径前缀部分命中，**红** = 模型多出或错检。
`.trim()
