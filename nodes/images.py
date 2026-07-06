import os
import json
import torch
import requests
import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from base64 import b64encode
from io import BytesIO

from ..core.utils import clean_url

class LoadImageUrl:
	def __init__(self):
		pass

	@classmethod
	def INPUT_TYPES(s):
		return {
			"required": {
				"url": ("STRING", { "multiline": False, })
			}
		}

	RETURN_TYPES = ("IMAGE", "MASK")
	FUNCTION = "load_image_url"
	CATEGORY = "remote/image"
	TITLE = "Load Image (URL)"

	def load_image_url(self, url):
		with requests.get(url, stream=True) as r:
			r.raise_for_status()
			i = Image.open(r.raw)
		image = i.convert("RGB")
		image = np.array(image).astype(np.float32) / 255.0
		image = torch.from_numpy(image)[None,]
		if 'A' in i.getbands():
			mask = np.array(i.getchannel('A')).astype(np.float32) / 255.0
			mask = 1. - torch.from_numpy(mask)
		else:
			mask = torch.zeros((64,64), dtype=torch.float32, device="cpu")
		return (image, mask)

class SaveImageUrl:
	def __init__(self):
		pass

	@classmethod
	def INPUT_TYPES(s):
		return {
			"required": {
				"images": ("IMAGE", ),
				"url": ("STRING", { "multiline": False, }),
				"filename_prefix": ("STRING", {"default": "ComfyUI"}),
				"data_format": (["HTML_image", "Raw_data"],)
			},
			"hidden": {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"},
		}

	RETURN_TYPES = ()
	OUTPUT_NODE = True
	FUNCTION = "save_images"
	CATEGORY = "remote/image"
	TITLE = "Save Image (URL)"

	def save_images(self, images, url, data_format, filename_prefix="ComfyUI", prompt=None, extra_pnginfo=None):
		filename = os.path.basename(os.path.normpath(filename_prefix))

		counter = 1
		data = {}
		for image in images:
			i = 255. * image.cpu().numpy()
			img = Image.fromarray(np.clip(i, 0, 255).astype(np.uint8))
			meta = PngInfo()
			if prompt is not None:
				meta.add_text("prompt", json.dumps(prompt))
			if extra_pnginfo is not None:
				for x in extra_pnginfo:
					meta.add_text(x, json.dumps(extra_pnginfo[x]))
		
			file = f"{filename}_{counter:05}.png"

			buffer = BytesIO()
			img.save(buffer, "png", pnginfo=meta, compress_level=4)
			buffer.seek(0)
			encoded = b64encode(buffer.read()).decode('utf-8')
			data[file] = f"data:image/png;base64,{encoded}" if data_format == "HTML_image" else encoded
			counter += 1

		with requests.post(url, json=data) as r:
			r.raise_for_status()
		return ()

class CombineImageBatch:
	"""
	This isn't needed anymore but I used it in too many places so I'm keeping it...
	"""
	def __init__(self):
		pass

	@classmethod
	def INPUT_TYPES(s):
		return {
			"required": {
				"images_a": ("IMAGE",),
				"images_b": ("IMAGE",),
			}
		}

	RETURN_TYPES = ("IMAGE",)
	RETURN_NAMES = ("images",)
	FUNCTION = "combine_images"
	CATEGORY = "remote/image"
	TITLE = "Combine images"

	def combine_images(self,images_a,images_b):
		try:
			out = torch.cat((images_a,images_b), 0)
		except RuntimeError:
			print(f"Imagine size mismatch! {images_a.size()}, {images_b.size()}")
			out = images_a
		return (out,)


class UploadImageToRemote:
	"""
	Push a local IMAGE to a remote ComfyUI's input folder via the native
	POST /upload/image endpoint, so a remote workflow's LoadImage node can
	pick it up. This is the missing link for "relay" pipelines: generate on
	the local machine, then hand the result to the remote machine as the
	input for img2img / upscale / img2video etc.

	Returns:
	- filename    : the filename assigned by the remote server (STRING)
	- remote_apply: a REMOTEAPPLY tuple that can be plugged straight into
	                RemoteChainStart / RemoteQueueSimple(Nux) to set the
	                target LoadImage node's `image` input to this filename.
	"""
	def __init__(self):
		pass

	@classmethod
	def INPUT_TYPES(s):
		return {
			"required": {
				"images": ("IMAGE",),
				"remote_url": ("STRING", {
					"multiline": False,
					"default": "http://127.0.0.1:8288/",
				}),
				"target_nodeid": ("STRING", {"default": ""}),
				"target_param": ("STRING", {"default": "image"}),
				"filename_prefix": ("STRING", {"default": "netdist_relay"}),
			},
		}

	RETURN_TYPES = ("STRING", "REMOTEAPPLY",)
	RETURN_NAMES = ("filename", "remote_apply",)
	FUNCTION = "upload"
	CATEGORY = "remote/image"
	TITLE = "Upload Image to remote"

	def upload(self, images, remote_url, target_nodeid, target_param, filename_prefix):
		remote_url = clean_url(remote_url)

		# Only the first image of the batch is uploaded, since a LoadImage
		# node on the remote side consumes a single file. Uploading the whole
		# batch would need multiple LoadImage targets, which the chain can't
		# address yet.
		image = images[0]
		i = 255. * image.cpu().numpy()
		img = Image.fromarray(np.clip(i, 0, 255).astype(np.uint8))

		buffer = BytesIO()
		img.save(buffer, "png", compress_level=4)
		buffer.seek(0)

		filename = f"{filename_prefix}.png"
		files = {"image": (filename, buffer, "image/png")}
		# overwrite=true keeps the filename stable across runs so IS_CHANGED
		# on the remote LoadImage doesn't accumulate stale files.
		data = {"overwrite": "true", "type": "input"}

		r = requests.post(f"{remote_url}/upload/image", files=files, data=data, timeout=16)
		r.raise_for_status()
		resp = r.json()

		# The server may sanitize/rename or place it in a subfolder.
		remote_name = resp.get("name", filename)
		subfolder = resp.get("subfolder", "")
		remote_ref = f"{subfolder}/{remote_name}" if subfolder else remote_name

		remote_apply = (target_nodeid, target_param, remote_ref, "STRING")
		return (remote_ref, remote_apply)

	@classmethod
	def IS_CHANGED(s, images, remote_url, target_nodeid, target_param, filename_prefix):
		# Re-upload whenever the incoming image tensor changes.
		return hash((float(images.sum().item()), tuple(images.shape), remote_url, target_nodeid, target_param, filename_prefix))


NODE_CLASS_MAPPINGS = {
	"LoadImageUrl" : LoadImageUrl,
	"SaveImageUrl" : SaveImageUrl,
	"CombineImageBatch" : CombineImageBatch,
	"UploadImageToRemote" : UploadImageToRemote,
}
