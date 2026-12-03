// SPDX-License-Identifier: MIT
// Dump Resonite MeshX files to <out>/<name>.json (index) + <name>.bin (little-endian arrays) for the Blender importer.
// usage: MeshxDump <ResoniteDir> <outDir> <meshxFile>...
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using System.Text.Json;

if (args.Length < 3) { Console.Error.WriteLine("usage: MeshxDump <ResoniteDir> <outDir> <meshxFile>..."); return 2; }
string dir = Path.GetFullPath(args[0]);
string outDir = Path.GetFullPath(args[1]);
Directory.CreateDirectory(outDir);
AssemblyLoadContext.Default.Resolving += (_, n) => { var c = Path.Combine(dir, n.Name + ".dll"); return File.Exists(c) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(c) : null; };
var assets = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.Combine(dir, "Elements.Assets.dll"));
Type meshT = assets.GetType("Elements.Assets.MeshX", true);
int rc = 0;
foreach (var path in args.Skip(2))
{
    try { Dump(path); }
    catch (Exception e) { Console.Error.WriteLine($"{path}: {e.GetBaseException().Message}"); rc = 1; }
}
return rc;

void Dump(string path)
{
    string name = Path.GetFileNameWithoutExtension(path);
    dynamic mesh = Activator.CreateInstance(meshT, path);
    int vc = mesh.VertexCount;
    using var bin = new FileStream(Path.Combine(outDir, name + ".bin"), FileMode.Create);
    var arrays = new Dictionary<string, object>();
    void Put(string key, Array src, int count, int floatsPer, string dtype = "f4")
    {
        if (src == null) return;
        var et = src.GetType().GetElementType();
        int elem = Marshal.SizeOf(et);
        int bytes = et.IsPrimitive ? count * floatsPer * elem : count * elem;  // flat float[]/int[] vs struct arrays (float3...)
        var buf = new byte[bytes];
        var h = GCHandle.Alloc(src, GCHandleType.Pinned);
        try { Marshal.Copy(h.AddrOfPinnedObject(), buf, 0, bytes); } finally { h.Free(); }
        arrays[key] = new { offset = bin.Position, count, components = floatsPer, dtype, bytes };
        bin.Write(buf);
    }
    void PutInts(string key, int[] src, int count, int per) => Put(key, src, count, per, "i4");
    Put("positions", mesh.RawPositions, vc, 3);
    if (mesh.HasNormals) Put("normals", mesh.RawNormals, vc, 3);
    if (mesh.HasTangents) Put("tangents", mesh.RawTangents, vc, 4);
    if (mesh.HasColors) Put("colors", mesh.RawColors, vc, 4);
    for (int uv = 0; uv < (int)mesh.UV_ChannelCount; uv++)
    {
        if ((bool)mesh.HasUV_2D(uv)) { Put("uv" + uv, (Array)mesh.GetRawUVs(uv), vc, 2); continue; }
        // 3D/4D channels (e.g. from some imports) still carry u, v first: dump those two in the same 2-float layout
        int dim = (bool)mesh.HasUV_3D(uv) ? 3 : (bool)mesh.HasUV_4D(uv) ? 4 : 0;
        if (dim == 0) continue;
        float[] f = ToFloats(dim == 3 ? (Array)mesh.GetRawUVs_3D(uv) : (Array)mesh.GetRawUVs_4D(uv), vc * dim);
        var uv2 = new float[vc * 2];
        for (int v = 0; v < vc; v++) { uv2[v * 2] = f[v * dim]; uv2[v * 2 + 1] = f[v * dim + 1]; }
        Put("uv" + uv, uv2, vc, 2);
    }
    if (mesh.HasBoneBindings) Put("bone_bindings", mesh.RawBoneBindings, vc, 8, "i4x4f4x4");
    var subs = new List<object>();
    int si = 0;
    foreach (dynamic sm in mesh.Submeshes)
    {
        string topo = sm.Topology.ToString();
        int n = sm.IndicieCount;
        PutInts("submesh" + si, (int[])sm.RawIndicies, n, 1);
        subs.Add(new { index = si, topology = topo, indices = "submesh" + si, count = n });
        si++;
    }
    var bones = new List<object>();
    foreach (dynamic b in mesh.Bones)
    {
        object bp = b.BindPose;
        var m = new float[16];
        var h = GCHandle.Alloc(m, GCHandleType.Pinned);
        try { Marshal.StructureToPtr(bp, h.AddrOfPinnedObject(), false); } finally { h.Free(); }
        bones.Add(new { name = (string)b.Name, bind_pose_row_major = m });
    }
    var shapes = new List<object>();
    int bsi = 0;
    foreach (dynamic bs in mesh.BlendShapes)
    {
        var frames = new List<object>();
        int fi = 0;
        foreach (dynamic fr in bs.Frames)
        {
            // sparse: only vertices whose position or normal delta is non-zero
            Array pos = fr.RawPositions; Array nrm = bs.HasNormals ? fr.RawNormals : null;
            float[] p = ToFloats(pos, vc * 3); float[] nn = nrm != null ? ToFloats(nrm, vc * 3) : null;
            var idxs = new List<int>();
            for (int v = 0; v < vc; v++)
            {
                bool nz = Math.Abs(p[v * 3]) + Math.Abs(p[v * 3 + 1]) + Math.Abs(p[v * 3 + 2]) > 1e-9f;
                if (!nz && nn != null) nz = Math.Abs(nn[v * 3]) + Math.Abs(nn[v * 3 + 1]) + Math.Abs(nn[v * 3 + 2]) > 1e-9f;
                if (nz) idxs.Add(v);
            }
            var ia = idxs.ToArray();
            var pd = new float[ia.Length * 3]; var nd = nn != null ? new float[ia.Length * 3] : null;
            for (int k = 0; k < ia.Length; k++) for (int c = 0; c < 3; c++) { pd[k * 3 + c] = p[ia[k] * 3 + c]; if (nd != null) nd[k * 3 + c] = nn[ia[k] * 3 + c]; }
            string key = $"bs{bsi}_f{fi}";
            PutInts(key + "_idx", ia, ia.Length, 1);
            Put(key + "_pos", pd, ia.Length, 3);
            if (nd != null) Put(key + "_nrm", nd, ia.Length, 3);
            frames.Add(new { weight = (float)fr.Weight, key, count = ia.Length });
            fi++;
        }
        shapes.Add(new { name = (string)bs.Name, frames });
        bsi++;
    }
    var index = new { schema = "dadmod.meshx-dump/1", source = Path.GetFileName(path), vertex_count = vc, uv_channels = (int)mesh.UV_ChannelCount,
        arrays, submeshes = subs, bones, blendshapes = shapes };
    File.WriteAllText(Path.Combine(outDir, name + ".json"), JsonSerializer.Serialize(index, new JsonSerializerOptions { WriteIndented = false }));
    Console.WriteLine($"{name}: {vc} verts, {subs.Count} submeshes, {bones.Count} bones, {shapes.Count} blendshapes");
}

float[] ToFloats(Array src, int n)
{
    var f = new float[n];
    if (src == null) return f;
    var h = GCHandle.Alloc(src, GCHandleType.Pinned);
    try { Marshal.Copy(h.AddrOfPinnedObject(), f, 0, Math.Min(n, src.Length * Marshal.SizeOf(src.GetType().GetElementType()) / 4)); } finally { h.Free(); }
    return f;
}
