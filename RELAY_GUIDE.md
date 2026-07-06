# NetDist_Plus 接力生图（Relay）使用说明

本扩展在原 NetDist_Plus 基础上新增了 **`UploadImageToRemote`（Upload Image to remote）** 节点，
用于实现「接力生图」：本机先文生图，再把结果图推送到另一台机器的 ComfyUI，
由对方用它自己的（不同的）工作流做图生图 / 放大 / 图生视频，最后把结果取回本机。

---

## 一、改动了什么

只改动 / 新增了 **一个文件**：

- `nodes/images.py` —— 新增 `UploadImageToRemote` 节点类，并在 `NODE_CLASS_MAPPINGS` 中注册。

没有改动任何其他文件，原有节点与功能完全不受影响。

---

## 二、部署到其他机器

**只需要「主控机」（发起接力的本机）安装本扩展。** 对方（远端）机器保持普通 ComfyUI 即可，
只要它安装了对应工作流用到的节点和模型。

在主控机上，二选一：

### 方式 A：整包替换（推荐）
把整个 `ComfyUI_NetDist_Plus` 文件夹放进对方主控机的
`ComfyUI/custom_nodes/` 目录，重启 ComfyUI。

### 方式 B：只更新单文件
如果目标机器已装有旧版 NetDist_Plus，只需用本包内的
`nodes/images.py` 覆盖对方同名文件，重启 ComfyUI。

> 依赖：仅需 `requests`（NetDist 本来就依赖），无额外依赖。

---

## 三、远端机器的准备

1. 远端 ComfyUI 启动时必须加 `--listen`，让局域网可访问，例如：
   ```
   python main.py --listen --port 8188
   ```
2. 在远端（或在本机浏览器打开 `http://远端IP:8188`）用原生连线搭好
   图生图 / 放大 / 图生视频工作流，测试能正常跑。
3. 把该工作流 **导出为 API 格式 JSON**
   （ComfyUI 设置里开启 dev mode → 菜单出现 "Save (API Format)"）。
4. 记下工作流里 **加载图像节点（LoadImage）的节点 ID**（见第五节）。

---

## 四、导入远端工作流 JSON 到本机

本机的 `Load workflow (disk)` 节点只能读取 **ComfyUI 的 `input` 目录** 里的 `.json` 文件。
所以要先把导出的 JSON 复制进去：

```
cp 你的工作流.json  ComfyUI/input/
```

复制后**刷新浏览器页面**，`Load workflow (disk)` 的下拉列表里就会出现该文件。

> 每次远端更新了工作流并重新导出，都要再复制（或覆盖）一次到 `input` 目录。

---

## 五、如何找到「加载图像节点」的 ID

API 格式的 JSON 里，**每个顶层的键就是节点 ID**。找到 `class_type` 为 `LoadImage`
（`_meta.title` 通常是「加载图像」）的那一项，它的键就是 ID。例如：

```json
"11": {
  "inputs": { "image": "ComfyUI_temp_xxx.png" },
  "class_type": "LoadImage",
  "_meta": { "title": "加载图像" }
}
```

这里 LoadImage 的 ID 就是 `11`，它的 `image` 就是接力时要被替换成本机上传图的参数。

---

## 六、完整接力工作流连线

```
本机 KSampler → VAEDecode  (本机文生图结果)
   │
   ├─→ UploadImageToRemote          ← 你已连好这一步
   │       remote_url    = http://远端IP:8188/
   │       target_nodeid = 11        （远端 LoadImage 的 ID）
   │       target_param  = image
   │       filename_prefix = netdist_relay
   │       └─ remote_apply ─────────────┐
   │                                    │
Load workflow(disk) 远端.json ─→ workflow ┐
                                          │
                RemoteChainStart(Nux) ←───┘
                    workflow      ← 远端工作流 JSON
                    remoteapply1  ← UploadImageToRemote.remote_apply
                    seed / batch / trigger
                    └─ remote_chain ─┐
                                     │
                RemoteQueueWorker ←──┘
                    remote_url = http://远端IP:8188/
                    enabled    = true
                    outputs    = any        ← 关键，见下
                    └─ remote_info ─┐
                                    │
                      FetchRemote ←─┘
                        final_image ← 本机任意 IMAGE（占位/失败回退用）
                        remote_info ← RemoteQueueWorker.remote_info
                        └─ IMAGE → SaveImage / PreviewImage（本机）
```

---

## 七、关键设置（务必注意的几个坑）

1. **`RemoteQueueWorker` 的 `outputs` 必须设为 `any`。**
   默认值 `final_image` 会把远端工作流里的 `PreviewImage` / `SaveImage` 节点删除
   （它预期用 `FetchRemote` 节点做输出标记）。若远端工作流里没有 `FetchRemote`，
   必须选 `any`，才能保留输出节点、正常取回图像。

2. **`FetchRemote` 的 `final_image` 输入只是回退占位。**
   远端失败时会返回一张同尺寸黑图。随便接本机一张 IMAGE 即可，接上传的那张最方便。

3. **`FetchRemote` 的输出必须接到本机的 `SaveImage` / `PreviewImage`** 才会被执行，
   整条链靠图依赖串联，执行顺序自动保证：本机生成 → 上传 → 派发远端 → 轮询取回。

4. **seed 自动注入**：`RemoteChainStart(Nux)` 会把 seed 注入远端第一个含 seed 的节点
   （通常就是 KSampler），无需额外配置。

5. **denoise（重绘强度）** 由远端工作流自身的 KSampler 决定。img2img 常见值 0.4~0.7，
   若想改，在远端工作流里改或用额外的 `RemoteApply` 覆盖对应节点参数。

---

## 八、UploadImageToRemote 节点参数说明

| 参数 | 说明 |
|---|---|
| `images` | 要上传的本机图像（只取 batch 第一张） |
| `remote_url` | 远端 ComfyUI 地址，如 `http://192.168.123.208:8188/` |
| `target_nodeid` | 远端工作流里 LoadImage 节点的 ID |
| `target_param` | 要替换的参数名，默认 `image` |
| `filename_prefix` | 上传到远端的文件名前缀，默认 `netdist_relay`（`overwrite=true`，同名覆盖，不堆积垃圾文件） |

**输出：**
- `filename`：远端服务器实际保存的文件名（含子目录时带前缀）
- `remote_apply`：REMOTEAPPLY 元组 `(nodeid, param, value, "STRING")`，直接接
  `RemoteChainStart(Nux)` / `RemoteQueueSimple(Nux)` 的 `remoteapply` 槽

---

## 九、工作原理简述

1. `UploadImageToRemote` 把本机图转 PNG，通过 ComfyUI 原生的
   `POST /upload/image`（multipart，`type=input`，`overwrite=true`）写入远端 input 目录。
2. 返回的 `remote_apply` 让 `RemoteChainStart` 把远端工作流 JSON 里
   LoadImage 节点的 `image` 参数改成刚上传的文件名。
3. `RemoteQueueWorker` 先清空远端队列，再把改好的工作流 POST 到远端 `/prompt`。
4. `FetchRemote` 轮询远端 `/history`，按 job_id 匹配，生成后用 `/view` 把图下载回本机。

---

## 十、局限

- 一次只上传 batch 里的第一张图（一个 LoadImage 对应单文件）。
  批量接力需要多个 LoadImage 目标，当前链尚不支持寻址。
- 需两机在同一局域网，远端已 `--listen` 并安装好对应节点与模型。


