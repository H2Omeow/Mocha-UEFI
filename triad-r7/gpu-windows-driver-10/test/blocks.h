/* SPDX-License-Identifier: GPL-2.0 */
/* Where a pixel of a picture lies, written apart from ../model and ../hw. Blocks: 64 bytes by 8 lines, 512 bytes; in them 16
 * bytes lie together, in the order of this table (../../gpu-direct3d/test/gpu.py, which the tablet's own pictures have
 * confirmed). */
static u32 pixel_offset(const struct gk_surface *s, u32 bytes, u32 x, u32 y)
{
	static const unsigned short lay[8][4] = {
		{ 0, 32, 256, 288 }, { 16, 48, 272, 304 }, { 64, 96, 320, 352 }, { 80, 112, 336, 368 },
		{ 128, 160, 384, 416 }, { 144, 176, 400, 432 }, { 192, 224, 448, 480 }, { 208, 240, 464, 496 },
	};
	u32 rows = 1u << (s->blocks >> 4), across = (s->width * bytes + 63) / 64;

	x *= bytes;
	return s->pitch ? y * s->pitch + x :
	       (y / 8 / rows * across + x / 64) * rows * 512 + y / 8 % rows * 512 + lay[y % 8][x % 64 / 16] + x % 16;
}
