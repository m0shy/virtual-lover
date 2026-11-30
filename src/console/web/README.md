# 统一控制台前端

Vue 3 + TypeScript + Vite。构建产物 `dist/` 随审定提交；源码重建使用 Node.js 24.18.0 和锁定依赖。

后端在上一级的 `server.py`（FastAPI）。前端只和它提供的 `/api/console/*` 说话。

## 开发

```powershell
# 从仓库根目录启动独立构建；核对 dist 的完整文件集合与字节。
python -B scripts/frontend_integrity.py
```

在权限受控的独立副本里使用 `npm ci --ignore-scripts` 和 `npm run build --ignore-scripts` 更新候选产物，再从干净 Git 检出独立核验。构建输入按 `.gitattributes` 使用 LF；混合行尾可能改变 Vue 分包指纹。Vite 不代理到原安装。不要直接启动单个容器绕开启动检查。

## 测试

```bash
node node_modules/@playwright/test/cli.js install chromium
node node_modules/@playwright/test/cli.js test --project=mock --workers=1
```

## 目录

- `src/views/` 页面；`src/components/` 组件；`src/api.ts` 后端接口封装；`src/statusStore.ts` 全局状态轮询
- `src/terms.ts` 产品用语：技术名到界面用词的映射
- `e2e/console.mock.spec.ts` 是唯一启用的 Playwright 项目，不接真实后端。旧真栈测试和自动读取本机口令的截图脚本已退役。

## 约定

- 界面上不出现技术词（NapCat、provider 之类），诊断抽屉里的原始证据除外。
- 每一项状态都要如实反映后端探针的结果：探不到就说探不到，不显示默认的“正常”。
