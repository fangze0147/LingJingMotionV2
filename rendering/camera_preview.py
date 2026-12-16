"""演示录屏用摄像头小窗，只绘制画面，不读取设备或修改手部数据。"""

import numpy as np
import pygame

from common.contracts import CanvasSpec


class CameraPreview:
    def __init__(self, canvas: CanvasSpec, font: pygame.font.Font):
        self.font = font
        self.visible = True
        self._image: pygame.Surface | None = None
        self.timestamp: float | None = None
        self.image_size = (min(320, max(1, canvas.width // 4)),
                           min(180, max(1, canvas.height // 4)))
        self.margin, self.padding, self.header = 16, 8, 26

    def update_frame(self, frame, timestamp: float) -> None:
        """A 的 frame 已镜像，保持方向；只进行 BGR→RGB 显示转换。"""
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or (
            frame.ndim != 3 or frame.shape[2] != 3 or min(frame.shape[:2]) <= 0
        ):
            raise ValueError("Camera preview requires a nonempty uint8 BGR frame")
        height, width = frame.shape[:2]
        image = pygame.image.frombuffer(frame.tobytes(), (width, height), "BGR")
        scale = min(self.image_size[0] / width, self.image_size[1] / height)
        fitted = (max(1, round(width * scale)), max(1, round(height * scale)))
        self._image = pygame.transform.smoothscale(image, fitted)
        self.timestamp = timestamp

    def image_rect(self, surface: pygame.Surface) -> pygame.Rect:
        """返回左下角的图像区域，不含标题与边框。"""
        width, height = self.image_size
        return pygame.Rect(self.margin + self.padding,
                           surface.get_height() - self.margin - self.padding - height,
                           width, height)

    def draw(self, surface: pygame.Surface, now: float) -> None:
        if not self.visible:
            return
        area = self.image_rect(surface)
        card = pygame.Rect(area.x-self.padding, area.y-self.header-self.padding,
                           area.width+2*self.padding, area.height+self.header+2*self.padding)
        pygame.draw.rect(surface, (11, 20, 36), card, border_radius=10)
        pygame.draw.rect(surface, (62, 94, 129), card, 1, border_radius=10)
        pygame.draw.rect(surface, (2, 5, 12), area)
        fresh = self.timestamp is not None and now-self.timestamp < .5
        color = (88, 223, 169) if fresh else (246, 190, 90)
        pygame.draw.circle(surface, color, (card.x+15, card.y+17), 4)
        label = "实时摄像头" if fresh else ("等待摄像头更新" if self._image else "摄像头初始化中")
        text = self.font.render(label, True, (224, 235, 250))
        old_clip = surface.get_clip()
        surface.set_clip(card)
        surface.blit(text, (card.x+27, card.y+6))
        if self._image is not None:
            surface.blit(self._image, self._image.get_rect(center=area.center))
            if not fresh:
                shade = pygame.Surface(area.size, pygame.SRCALPHA)
                shade.fill((4, 8, 16, 120))
                surface.blit(shade, area)
        else:
            hint = self.font.render("正在连接…", True, (141, 162, 188))
            surface.set_clip(area)
            surface.blit(hint, hint.get_rect(center=area.center))
        surface.set_clip(old_clip)
