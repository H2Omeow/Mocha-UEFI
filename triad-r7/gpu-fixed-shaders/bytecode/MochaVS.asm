vs_4_0
dcl_output_siv o0.xyzw, position
dcl_input_sgv v0.x, vertex_id
dcl_temps 2
ieq r0.x, v0.x, l(1)
movc r0.x, r0.x, l(3), l(0xffffffff)
ieq r0.y, v0.x, l(2)
movc r0.y, r0.y, l(0xfffffffd), l(1)
itof r0.x, r0.x
mov r1.x, r0.x
itof r0.x, r0.y
mov r1.y, r0.x
mov r1.z, l(0)
mov r1.w, l(1.00000000e+00)
mov o0.xyzw, r1.xyzw
ret
