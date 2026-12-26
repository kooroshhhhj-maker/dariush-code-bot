import os
import base64
import asyncio
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

from image_generator import (
    CLOUDFLARE_API_TOKEN,
    CLOUDFLARE_ACCOUNT_ID,
)

BASE_DIR = Path(__file__).resolve().parent.parent
IMAGE_DIR = BASE_DIR / "data" / "image_edits"
IMAGE_DIR.mkdir(parents=True, exist_ok=True)

MODEL = "@cf/black-forest-labs/flux-2-klein-4b"


def edit_image_sync(image_path, prompt):
    """Edit an uploaded image using Cloudflare FLUX.2 Klein."""

    if not CLOUDFLARE_API_TOKEN or not CLOUDFLARE_ACCOUNT_ID:
        raise RuntimeError("Cloudflare credentials are missing.")

    url = (
        "https://api.cloudflare.com/client/v4/accounts/"
        f"{CLOUDFLARE_ACCOUNT_ID}/ai/run/{MODEL}"
    )

    with open(image_path, "rb") as f:
        image_bytes = f.read()

    with Image.open(BytesIO(image_bytes)) as img:
        img.verify()
        image_format = (img.format or "PNG").upper()

    mime_types = {
        "JPEG": ("image/jpeg", "input.jpg"),
        "PNG": ("image/png", "input.png"),
        "WEBP": ("image/webp", "input.webp"),
    }

    mime_type, filename = mime_types.get(
        image_format,
        ("image/png", "input.png"),
    )

    final_prompt = (
        "Edit this image according to the user's request. "
        "Preserve the original subject and all details that "
        "the user did not ask to change. "
        f"User request: {prompt}"
    )

    response = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"
        },
        files={
            "input_image_0": (
                filename,
                image_bytes,
                mime_type,
            )
        },
        data={"prompt": final_prompt},
        timeout=180,
    )

    response.raise_for_status()
    result = response.json()

    if not result.get("success"):
        raise RuntimeError("Cloudflare image editing failed.")

    image_base64 = result.get("result", {}).get("image")

    if not image_base64:
        raise RuntimeError("No edited image was returned.")

    if "," in image_base64:
        image_base64 = image_base64.split(",", 1)[1]

    output_bytes = base64.b64decode(image_base64)

    with Image.open(BytesIO(output_bytes)) as img:
        img.verify()

    output = BytesIO(output_bytes)
    output.name = "dariush_edited.jpg"
    output.seek(0)

    return output


async def receive_image(update, context):
    message = update.message

    if not message or not update.effective_user:
        return

    if context.user_data.get("mode") not in {
        "image_edit_upload",
        "pixel_art_upload",
    }:
        return

    photo = message.photo[-1] if message.photo else message.document

    if not photo:
        return

    if message.document:
        if not (message.document.mime_type or "").startswith("image/"):
            await message.reply_text("Please send a valid image.")
            return

    if photo.file_size and photo.file_size > 10 * 1024 * 1024:
        await message.reply_text(
            "Image is too large. Please send an image under 10 MB."
        )
        return

    user_id = update.effective_user.id
    image_path = IMAGE_DIR / f"{user_id}_input"

    try:
        telegram_file = await context.bot.get_file(photo.file_id)
        await telegram_file.download_to_drive(
            custom_path=str(image_path)
        )

        if context.user_data.get("mode") == "pixel_art_upload":
            context.user_data["mode"] = None

            status = await message.reply_text(
                "🕹️ Converting your photo to Pixel Art..."
            )

            try:
                edited_image = await asyncio.to_thread(
                    edit_image_sync,
                    str(image_path),
                    (
                        "Transform this image into high-quality retro pixel art. "
                        "Preserve the original subject, composition, pose, "
                        "and recognizable details. Use crisp visible square pixels, "
                        "a cohesive limited color palette, and a polished 16-bit "
                        "video game aesthetic. Do not change the subject."
                    ),
                )

                await message.reply_photo(
                    photo=edited_image,
                    caption="🕹️ Your Pixel Art is ready!",
                )
                await status.delete()

            except Exception as error:
                print("PIXEL ART EDIT ERROR:", repr(error))
                await status.edit_text(
                    "❌ Pixel Art conversion failed. Please try again."
                )

            finally:
                try:
                    os.remove(image_path)
                except OSError:
                    pass

            return

        context.user_data["image_edit_path"] = str(image_path)
        context.user_data["mode"] = "image_edit_prompt"

        await message.reply_text(
            "🎨 Image received!\n\n"
            "Now describe how you want me to edit it.\n"
            "For example: change the background to a snowy forest."
        )

    except Exception as error:
        print("IMAGE DOWNLOAD ERROR:", repr(error))
        await message.reply_text(
            "❌ Could not download this image. Please try again."
        )


async def edit_image_handler(update, context):
    message = update.message

    if not message or not update.effective_user:
        return

    if context.user_data.get("mode") != "image_edit_prompt":
        return

    prompt = (message.text or "").strip()

    if not prompt:
        await message.reply_text("Please describe the edit you want.")
        return

    image_path = context.user_data.get("image_edit_path")

    if not image_path or not os.path.isfile(image_path):
        context.user_data.pop("mode", None)
        context.user_data.pop("image_edit_path", None)
        await message.reply_text(
            "Your original image was not found. Please send it again."
        )
        return

    context.user_data["mode"] = None
    status = await message.reply_text(
        "🎨 Editing your image. Please wait..."
    )

    try:
        edited_image = await asyncio.to_thread(
            edit_image_sync,
            image_path,
            prompt,
        )

        await message.reply_photo(
            photo=edited_image,
            caption="✨ Your edited image is ready!",
            read_timeout=60,
            write_timeout=60,
            connect_timeout=30,
        )

        await status.delete()

    except Exception as error:
        print("IMAGE EDIT ERROR:", type(error).__name__, str(error))
        await status.edit_text(
            "❌ Image editing failed. Please try again."
        )

    finally:
        context.user_data.pop("image_edit_path", None)

        try:
            os.remove(image_path)
        except OSError:
            pass
