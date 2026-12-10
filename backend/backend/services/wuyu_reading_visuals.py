"""Transport previews of verified originals. Original media is never overwritten."""
import hashlib
import io
from pathlib import Path
from PIL import Image, ImageOps
from .wuyu_errors import PipelineError, check_cancel
from .wuyu_materials import allowed_file

# Many vision backends reject a whole request when one image is more than 200:1
# (a slide divider or hairline). Such pictures carry no readable content, so
# they are never sent to the reader. 100:1 leaves headroom below that limit.
MAX_VISUAL_ASPECT = 100


def extreme_aspect(asset, limit=MAX_VISUAL_ASPECT):
    """True for decorative strips whose recorded size exceeds the aspect limit."""
    try:
        width, height = int(asset.get('width') or 0), int(asset.get('height') or 0)
    except (AttributeError, TypeError, ValueError):
        return False
    return width > 0 and height > 0 and max(width, height) / min(width, height) > limit


def verify_reader_image_integrity(task, config, cancel_check=None):
    """Cached image ACKs remain valid only for the same accessible originals."""
    roots = config.get('WUYU_ALLOWED_MATERIAL_ROOTS') or [config.get('UPLOAD_FOLDER')]
    roots = [roots] if isinstance(roots, str) else roots
    for asset in task.get('visual_inputs', []):
        check_cancel(cancel_check)
        try:
            path = allowed_file(asset['path'], roots)
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                while block := stream.read(1024 * 1024):
                    check_cancel(cancel_check);digest.update(block)
            if digest.hexdigest() != asset['sha256']:
                raise PipelineError('source_asset_hash_mismatch','已缓存阅读的原图已变化，不能复用旧图片确认。')
        except (PipelineError, OSError) as error:
            if isinstance(error, PipelineError) and error.code != 'material_not_found':failure = error
            else:failure = PipelineError('source_image_unreadable','已缓存阅读的原图缺失或不可读取。可替换或明确排除此图。')
            failure.source_asset_id = asset['id'];failure.material_id = asset.get('material_id')
            raise failure from None


TRANSPORT_LIMIT_BYTES = 34 * 1024 * 1024
MAX_IMAGES_PER_REQUEST = 600
_TRANSPORT_COST = {}


def visual_transport_budget(brief):
    """The same body budget reader_images() enforces when it builds the request."""
    return TRANSPORT_LIMIT_BYTES - len(__import__('json').dumps(brief or {}).encode())


def _encode_preview(raw):
    with Image.open(io.BytesIO(raw)) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
        image.thumbnail((3072,3072),Image.Resampling.LANCZOS)
        if max(image.size)/max(1,min(image.size))>MAX_VISUAL_ASPECT:
            return None
        if min(image.size)<32:
            scale=32/min(image.size)
            image=image.resize((round(image.width*scale),round(image.height*scale)),Image.Resampling.LANCZOS)
        output = io.BytesIO();image.save(output,'JPEG',quality=94,subsampling=0)
        return output.getvalue()


def visual_transport_cost(asset, config):
    """op209: base64 bytes this original will occupy in a reader request.

    Computed with the very encoder reader_images() uses, so planning and dispatch
    agree byte for byte. Unreadable files cost 0 here: dispatch still reports the
    real, specific error for them. Cached by content hash (originals are immutable).
    """
    key = asset.get('sha256')
    if key in _TRANSPORT_COST:
        return _TRANSPORT_COST[key]
    roots = config.get('WUYU_ALLOWED_MATERIAL_ROOTS') or [config.get('UPLOAD_FOLDER')]
    roots = [roots] if isinstance(roots,str)else roots
    try:
        raw = allowed_file(asset['path'], roots).read_bytes()
        if hashlib.sha256(raw).hexdigest() != key:
            return 0
        preview = _encode_preview(raw)
    except Exception:
        return 0
    cost = 0 if preview is None else (len(preview)+2)//3*4
    if key and len(_TRANSPORT_COST) < 20000:
        _TRANSPORT_COST[key] = cost
    return cost


def reader_images(task, config, cancel_check=None):
    images = []
    # Leave body room for base64 expansion, full original text and provider
    # protocol overhead. This transport limit is independent of context size.
    remaining = visual_transport_budget(task.get('brief',{}))
    roots = config.get('WUYU_ALLOWED_MATERIAL_ROOTS') or [config.get('UPLOAD_FOLDER')]
    roots = [roots] if isinstance(roots,str)else roots
    for asset in task.get('visual_inputs',[]):
        check_cancel(cancel_check)
        try:
            path = allowed_file(asset['path'], roots)
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != asset['sha256']:
                raise PipelineError('source_asset_hash_mismatch','阅读原图已变化；未使用其他图片替代。')
            preview = _encode_preview(raw)
            if preview is None:
                # Never forward a strip the model backend would reject; the
                # reader plan already excludes these, this is the last guard.
                raise PipelineError('source_image_unreadable','这一张原图长宽比过于极端，无法作为图像阅读。可明确排除此图后继续读取其余文字和图片。')
        except Exception as error:
            if isinstance(error, PipelineError) and error.code != 'material_not_found':failure = error
            elif isinstance(error, PipelineError):
                failure = PipelineError('source_image_unreadable','这一张原图文件缺失。可替换此图，或明确排除此图后继续读取其余文字和图片。')
            elif isinstance(error, (OSError, ValueError)):
                failure = PipelineError('source_image_unreadable','这一张原图无法解码。可替换此图，或明确排除此图后继续读取其余文字和图片。')
            else:raise
            failure.source_asset_id = asset['id']
            failure.material_id = asset.get('material_id')
            raise failure from None
        remaining -= (len(preview)+2)//3*4
        if remaining < 0 or len(images)>=MAX_IMAGES_PER_REQUEST:
            raise PipelineError('reading_visual_transport_limit','原图参考超过单次图文请求容量；原件保留，尚未发起模型调用。')
        images.append(preview)
    return images
