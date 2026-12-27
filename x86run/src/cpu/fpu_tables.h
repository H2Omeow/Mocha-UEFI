/* 由 tools/gen_fpu_tables.py 生成，不要手改。 */
typedef struct { u64 hi, lo; } q128;

/* 1/3!, 1/5!, ...（Q0.64） */
static const u64 sin_c[10] = {
    0x2aaaaaaaaaaaaaabull,
    0x0222222222222222ull,
    0x000d00d00d00d00dull,
    0x00002e3bc74aad8eull,
    0x0000006b99159fd5ull,
    0x00000000b092309dull,
    0x0000000000d73f9full,
    0x000000000000ca96ull,
    0x0000000000000098ull,
    0x0000000000000000ull,
};

/* 1/2!, 1/4!, ...（Q0.64） */
static const u64 cos_c[10] = {
    0x8000000000000000ull,
    0x0aaaaaaaaaaaaaabull,
    0x005b05b05b05b05bull,
    0x0001a01a01a01a02ull,
    0x0000049f93edde28ull,
    0x00000008f76c77fcull,
    0x000000000c9cba54ull,
    0x00000000000d73faull,
    0x0000000000000b41ull,
    0x0000000000000008ull,
};

/* 1/3, 1/5, ...（Q0.64），atan 和 atanh 共用 */
static const u64 odd_c[16] = {
    0x5555555555555555ull,
    0x3333333333333333ull,
    0x2492492492492492ull,
    0x1c71c71c71c71c72ull,
    0x1745d1745d1745d1ull,
    0x13b13b13b13b13b1ull,
    0x1111111111111111ull,
    0x0f0f0f0f0f0f0f0full,
    0x0d79435e50d79436ull,
    0x0c30c30c30c30c31ull,
    0x0b21642c8590b216ull,
    0x0a3d70a3d70a3d71ull,
    0x097b425ed097b426ull,
    0x08d3dcb08d3dcb09ull,
    0x0842108421084211ull,
    0x07c1f07c1f07c1f0ull,
};

/* atan(k/32)，Q2.126 */
static const q128 atan_t[33] = {
    { 0x0000000000000000ull, 0x0000000000000000ull },
    { 0x01ffd55bba97624aull, 0x84ef3aeedbb518c4ull },
    { 0x03feab76e59fbd38ull, 0xdb2c9e4b7038b835ull },
    { 0x05fb860980bc43a3ull, 0x049ab3f3c267c1b4ull },
    { 0x07f56ea6ab0bdb71ull, 0x9644bcc4f9f44478ull },
    { 0x09eb77746331362cull, 0x347619d250360fe8ull },
    { 0x0bdcbda5e72d8113ull, 0x47b0b4f881c9c748ull },
    { 0x0dc86ba949305102ull, 0x2f621a5c1cb552f0ull },
    { 0x0fadbafc96406eb1ull, 0x56dc79ef5f7a217eull },
    { 0x118bf5a30bf17826ull, 0x1948e91637f10532ull },
    { 0x1362773707ebcbcdull, 0x38b576931a4f5e65ull },
    { 0x1530ad9951cd49dbull, 0x5336feef7efb3d18ull },
    { 0x16f61941e4def08eull, 0x715464245b9fc890ull },
    { 0x18b24d394a1b256dull, 0xb42e8dd23ea1451cull },
    { 0x1a64eec3cc23fcb6ull, 0xc84f92bd2003ce27ull },
    { 0x1c0db4c94ec9ef8cull, 0xf8c63db2cf319700ull },
    { 0x1dac670561bb4f68ull, 0xadfc88bd978751a0ull },
    { 0x1f40dd0b541417cbull, 0x8cda478fabb91d98ull },
    { 0x20cafd29b6619f8aull, 0x92da8272d8694570ull },
    { 0x224abb37f7a551edull, 0x42511e3f11cad2bfull },
    { 0x23c01757bdfd67e6ull, 0xd720d78599710dd2ull },
    { 0x252b1cb2611c61bdull, 0x86313ce4fde28cbeull },
    { 0x268be0399c6f7688ull, 0x1089be388813fcefull },
    { 0x27e27f713d2de87bull, 0x3e2d249913c1c078ull },
    { 0x292f1f464d3dc249ull, 0x066a1fca915f6b28ull },
    { 0x2a71eaf7120c3d72ull, 0x245aa12d6f9e4cfdull },
    { 0x2bab130e2d363020ull, 0x051c978bcf9481c3ull },
    { 0x2cdacc7247c10da4ull, 0x5640505d1118be4eull },
    { 0x2e014f8af08c679cull, 0xf2cb69548429110full },
    { 0x2f1ed77aba62bca0ull, 0x35044c01ba03eca4ull },
    { 0x3033a16e2b149990ull, 0x227758b11ba4be89ull },
    { 0x313febfeafe3ef55ull, 0x232d0f442f278088ull },
    { 0x3243f6a8885a308dull, 0x313198a2e0370734ull },
};

/* ln2^(k+1)/(k+1)!（Q0.64） */
static const u64 exp_c[14] = {
    0xb17217f7d1cf79acull,
    0x3d7f7bff058b1d51ull,
    0x0e35846b82505fc6ull,
    0x0276556df749cee5ull,
    0x005761ff9e299cc4ull,
    0x000a184897c363c4ull,
    0x0000ffe5fe2c4586ull,
    0x0000162c0223a5c8ull,
    0x000001b5253d395eull,
    0x0000001e4cf5158cull,
    0x00000001e8cac735ull,
    0x000000001c3bd651ull,
    0x0000000001816193ull,
    0x0000000000131496ull,
};

/* 2^(k/16)，k = -16..16，Q2.126 */
static const q128 exp_t[33] = {
    { 0x2000000000000000ull, 0x0000000000000000ull },
    { 0x216ab0d9f3121ec5ull, 0x317256e30855306dull },
    { 0x22e57078faa2f5b9ull, 0xbef918a1d6294f24ull },
    { 0x2470f4dceac470cdull, 0x83f5b6382b96b276ull },
    { 0x260dfc14636e2a5bull, 0xd1ab48c60b90bdbeull },
    { 0x27bd4c982468446bull, 0x682447c27aee7f74ull },
    { 0x297fb5aa6c544e3aull, 0x872f5fd885c41c07ull },
    { 0x2b560fba90a852b1ull, 0x92602a323d668bb1ull },
    { 0x2d413cccfe779921ull, 0x165f626cdd52afa8ull },
    { 0x2f4228e7d6030dafull, 0xaa2047ed9b43ebdfull },
    { 0x3159ca845541b6b7ull, 0x4f8ab432593767ceull },
    { 0x3389230547e12038ull, 0xf88d60e3e57cb1bbull },
    { 0x35d13f32b5a75abdull, 0x0e69a2ee640b4ff8ull },
    { 0x383337bb0aa53844ull, 0x419625412374ccf3ull },
    { 0x3ab031b9f7490e4bull, 0xb40b5d6cdc1b953full },
    { 0x3d495f454921b30bull, 0x1ee7431ebb6603f1ull },
    { 0x4000000000000000ull, 0x0000000000000000ull },
    { 0x42d561b3e6243d8aull, 0x62e4adc610aa60d9ull },
    { 0x45cae0f1f545eb73ull, 0x7df23143ac529e48ull },
    { 0x48e1e9b9d588e19bull, 0x07eb6c70572d64ecull },
    { 0x4c1bf828c6dc54b7ull, 0xa356918c17217b7bull },
    { 0x4f7a993048d088d6ull, 0xd0488f84f5dcfee9ull },
    { 0x52ff6b54d8a89c75ull, 0x0e5ebfb10b88380eull },
    { 0x56ac1f752150a563ull, 0x24c054647acd1762ull },
    { 0x5a827999fcef3242ull, 0x2cbec4d9baa55f50ull },
    { 0x5e8451cfac061b5full, 0x54408fdb3687d7bdull },
    { 0x62b39508aa836d6eull, 0x9f156864b26ecf9cull },
    { 0x6712460a8fc24071ull, 0xf11ac1c7caf96377ull },
    { 0x6ba27e656b4eb57aull, 0x1cd345dcc8169fefull },
    { 0x70666f76154a7088ull, 0x832c4a8246e999e5ull },
    { 0x75606373ee921c97ull, 0x6816bad9b8372a7dull },
    { 0x7a92be8a92436616ull, 0x3dce863d76cc07e2ull },
    { 0x8000000000000000ull, 0x0000000000000000ull },
};

/* |log2(1+j/32)|，j = -8..16，Q16.112 */
static const q128 log_t[25] = {
    { 0x00006a3fe5c60429ull, 0x78605ff4edf5f974ull },
    { 0x00005b2c3da19723ull, 0xa80db6a048059281ull },
    { 0x00004caffb8dc3b9ull, 0xa1968925e378d67dull },
    { 0x00003ebfb1520c7cull, 0x69211fdec9e1ec5dull },
    { 0x0000315130157f7aull, 0x64ccd536fc5bec1aull },
    { 0x0000245b5b855669ull, 0x2da5a475e64e39c9ull },
    { 0x000017d60496cfbbull, 0x4c673b4511f8c2b5ull },
    { 0x00000bb9ca64ecacull, 0x6aaef2e1c07f0439ull },
    { 0x0000000000000000ull, 0x0000000000000000ull },
    { 0x00000b5d69bac77eull, 0xc3989b03784b5be1ull },
    { 0x00001663f6fac913ull, 0x167ccc5382614457ull },
    { 0x00002118b119b4f3ull, 0xc72c4f78dfa14aa5ull },
    { 0x00002b803473f7adull, 0x0f3f401624140d17ull },
    { 0x0000359ebc5b69d9ull, 0x27dfc23d9780306cull },
    { 0x00003f782d7204d0ull, 0x144751b3314f09deull },
    { 0x000049101eac381cull, 0xe60916e52e91300full },
    { 0x00005269e12f346eull, 0x2bf924afdbfd36bfull },
    { 0x00005b8887367433ull, 0x795e35482d13dc0full },
    { 0x0000646eea247c5cull, 0x22d2cad415ae1a71ull },
    { 0x00006d1fafdce20aull, 0x829051bbe3f6289eull },
    { 0x0000759d4f80cba8ull, 0x3bf8faf866415555ull },
    { 0x00007dea15a32c1bull, 0x3b3864c6001143d7ull },
    { 0x000086082806b1d5ull, 0x32c412ba94db12efull },
    { 0x00008df988f4ae80ull, 0x6f1da89d4ee66c37ull },
    { 0x000095c01a39fbd6ull, 0x879fa00b120a068cull },
};

static const q128 pi_q126 = { 0xc90fdaa22168c234ull, 0xc4c6628b80dc1cd1ull }, pi2_q126 = { 0x6487ed5110b4611aull, 0x62633145c06e0e69ull };
static const q128 two_over_ln2 = { 0xb8aa3b295c17f0bbull, 0xbe87fed0691d3e89ull }, ln2_q128 = { 0xb17217f7d1cf79abull, 0xc9e3b39803f2f6afull };   /* 2/ln2 / 4 和 ln2，Q0.128 */
/* 常数：64 位尾数的截断值、指数，以及四舍五入时是否进一 */
#define FC_L2T 0xd49a784bcd1b8afeull, 16384, 0
#define FC_L2E 0xb8aa3b295c17f0bbull, 16383, 1
#define FC_PI 0xc90fdaa22168c234ull, 16384, 1
#define FC_LG2 0x9a209a84fbcff798ull, 16381, 1
#define FC_LN2 0xb17217f7d1cf79abull, 16382, 1
