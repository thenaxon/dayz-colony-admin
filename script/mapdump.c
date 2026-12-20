// Map dump script for one DayZ server start.
// Appended to init.c by patch_init.py; CreateCustomMission must return MapDumpMission.
// Writes a map dump to $profile:mapdump/ as described in docs/PROTOCOL.md.
// The base class comes from the server init.c and is not part of the public script APIs.

class MapDumpMission extends CustomMission
{
	const int MAX_SURFACE_CELLS = 4096;
	const float BASE_SURFACE_CELL = 5.0;
	const string DUMP_DIR = "$profile:mapdump";

	int m_SurfaceRow;
	int m_NextHeightRow;
	int m_NextReportPercent;
	bool m_Finished;
	int m_SurfaceCells;
	int m_HeightCells;
	float m_SurfaceCellSize;
	float m_HeightCellSize;
	float m_WorldSize;
	string m_WorldName;
	string m_ConfigWorldName;

	ref array<string> m_Surfaces;
	ref map<string, int> m_SurfaceIndex;

	override void OnInit()
	{
		super.OnInit();
		m_SurfaceRow = 0;
		m_NextHeightRow = 0;
		m_NextReportPercent = 10;
		m_Finished = false;
		if (!g_Game.IsServer())
		{
			m_Finished = true;
			return;
		}

		string worldName = "";
		g_Game.GetWorldName(worldName);
		m_ConfigWorldName = worldName;
		worldName.ToLower();
		m_WorldName = worldName;

		float worldSize = 0;
		if (g_Game.GetWorld())
			worldSize = g_Game.GetWorld().GetWorldSize();
		if (worldSize <= 0)
		{
			Print("[mapdump] invalid world size");
			m_Finished = true;
			return;
		}
		m_WorldSize = worldSize;

		int factor = Math.Ceil(worldSize / (BASE_SURFACE_CELL * MAX_SURFACE_CELLS));
		if (factor < 1)
			factor = 1;
		m_SurfaceCellSize = BASE_SURFACE_CELL * factor;
		m_SurfaceCells = Math.Ceil(worldSize / m_SurfaceCellSize);
		m_HeightCellSize = m_SurfaceCellSize * 3.0;
		m_HeightCells = Math.Ceil(worldSize / m_HeightCellSize);

		m_Surfaces = new array<string>();
		m_SurfaceIndex = new map<string, int>();
		MakeDirectory(DUMP_DIR);
		if (!WriteMeta())
		{
			Print("[mapdump] failed to write meta.txt");
			m_Finished = true;
			return;
		}
		if (!WritePlaces())
		{
			Print("[mapdump] failed to write places.txt");
		}
	}

	override void OnUpdate(float timeslice)
	{
		super.OnUpdate(timeslice);
		if (m_Finished)
		{
			return;
		}
		if (m_Surfaces == null || m_SurfaceIndex == null)
		{
			m_Finished = true;
			return;
		}

		// One surface row per tick; a height row every third surface row.
		if (m_SurfaceRow < m_SurfaceCells)
		{
			if (m_NextHeightRow < m_HeightCells && m_SurfaceRow == m_NextHeightRow * 3)
			{
				if (!WriteHeightRow(m_NextHeightRow))
				{
					Print("[mapdump] failed to write height row " + m_NextHeightRow.ToString());
					m_Finished = true;
					return;
				}
				m_NextHeightRow = m_NextHeightRow + 1;
			}
			if (!WriteSurfaceRow(m_SurfaceRow))
			{
				Print("[mapdump] failed to write surface row " + m_SurfaceRow.ToString());
				m_Finished = true;
				return;
			}
			m_SurfaceRow = m_SurfaceRow + 1;

			int percent = (m_SurfaceRow * 100) / m_SurfaceCells;
			while (m_NextReportPercent <= percent)
			{
				Print("[colony] map dump " + m_NextReportPercent.ToString() + "%");
				m_NextReportPercent = m_NextReportPercent + 10;
			}
		}

		if (m_SurfaceRow >= m_SurfaceCells)
		{
			WriteSurfaces();
			if (!WriteDone())
			{
				Print("[mapdump] failed to write done.txt");
			}
			m_Finished = true;
		}
	}

	float SampleCoord(int index, float cellSize)
	{
		float value = (index + 0.5) * cellSize;
		if (value > m_WorldSize)
			value = m_WorldSize;
		return value;
	}

	bool WriteMeta()
	{
		string path = DUMP_DIR + "/meta.txt";
		FileHandle fh = OpenFile(path, FileMode.WRITE);
		if (fh == 0)
		{
			return false;
		}
		FPrintln(fh, "world " + m_WorldName);
		FPrintln(fh, "size " + m_WorldSize.ToString());
		FPrintln(fh, "heightCell " + m_HeightCellSize.ToString());
		FPrintln(fh, "heightCells " + m_HeightCells.ToString());
		FPrintln(fh, "surfaceCell " + m_SurfaceCellSize.ToString());
		FPrintln(fh, "surfaceCells " + m_SurfaceCells.ToString());
		CloseFile(fh);
		return true;
	}

	bool WriteHeightRow(int row)
	{
		float z = SampleCoord(row, m_HeightCellSize);
		int col;
		float x;
		float h;
		int dm;
		string path;
		FileHandle fh;

		path = DUMP_DIR + "/height_" + row.ToString() + ".txt";
		fh = OpenFile(path, FileMode.WRITE);
		if (fh == 0)
		{
			return false;
		}
		for (col = 0; col < m_HeightCells; col = col + 1)
		{
			x = SampleCoord(col, m_HeightCellSize);
			h = g_Game.SurfaceY(x, z);
			dm = Math.Round(h * 10.0);
			if (col > 0)
			{
				FPrint(fh, " ");
			}
			FPrint(fh, dm.ToString());
		}
		FPrintln(fh, "");
		CloseFile(fh);
		return true;
	}

	bool WriteSurfaceRow(int row)
	{
		float z = SampleCoord(row, m_SurfaceCellSize);
		int col;
		float x;
		string sname;
		int sidx;
		string path;
		FileHandle fh;

		path = DUMP_DIR + "/surface_" + row.ToString() + ".txt";
		fh = OpenFile(path, FileMode.WRITE);
		if (fh == 0)
		{
			return false;
		}
		for (col = 0; col < m_SurfaceCells; col = col + 1)
		{
			x = SampleCoord(col, m_SurfaceCellSize);
			sname = "";
			g_Game.SurfaceGetType(x, z, sname);
			if (g_Game.SurfaceIsSea(x, z))
			{
				sname = "__sea";
			}
			else if (g_Game.SurfaceIsPond(x, z))
			{
				sname = "__pond";
			}
			if (sname == "")
			{
				sname = "unknown";
			}
			sidx = GetSurfaceIndex(sname);
			if (col > 0)
			{
				FPrint(fh, " ");
			}
			FPrint(fh, sidx.ToString());
		}
		FPrintln(fh, "");
		CloseFile(fh);
		return true;
	}

	int GetSurfaceIndex(string name)
	{
		int idx;
		if (m_SurfaceIndex.Find(name, idx))
		{
			return idx;
		}
		idx = m_Surfaces.Count();
		m_Surfaces.Insert(name);
		m_SurfaceIndex.Insert(name, idx);
		return idx;
	}

	void WriteSurfaces()
	{
		string path = DUMP_DIR + "/surfaces.txt";
		FileHandle fh = OpenFile(path, FileMode.WRITE);
		if (fh == 0)
		{
			return;
		}
		int i;
		for (i = 0; i < m_Surfaces.Count(); i = i + 1)
		{
			FPrint(fh, i.ToString());
			FPrint(fh, " ");
			FPrint(fh, m_Surfaces.Get(i));
			FPrintln(fh, "");
		}
		CloseFile(fh);
	}

	bool WriteDone()
	{
		string path = DUMP_DIR + "/done.txt";
		FileHandle fh = OpenFile(path, FileMode.WRITE);
		if (fh == 0)
		{
			return false;
		}
		FPrintln(fh, "done");
		CloseFile(fh);
		return true;
	}

	bool WritePlaces()
	{
		string cfg = "CfgWorlds " + m_ConfigWorldName + " Names";
		int count = g_Game.ConfigGetChildrenCount(cfg);
		string path = DUMP_DIR + "/places.txt";
		FileHandle fh = OpenFile(path, FileMode.WRITE);
		if (fh == 0)
		{
			return false;
		}
		int i;
		string child;
		string base;
		string pname;
		string ptype;
		TFloatArray pos;
		int px;
		int pz;
		for (i = 0; i < count; i = i + 1)
		{
			child = "";
			if (g_Game.ConfigGetChildName(cfg, i, child))
			{
				base = cfg + " " + child;
				pname = "";
				ptype = "";
				g_Game.ConfigGetText(base + " name", pname);
				g_Game.ConfigGetText(base + " type", ptype);
				pos = new TFloatArray;
				g_Game.ConfigGetFloatArray(base + " position", pos);
				if (pos.Count() >= 2)
				{
					px = Math.Round(pos.Get(0));
					pz = Math.Round(pos.Get(pos.Count() - 1));
					FPrint(fh, ptype);
					FPrint(fh, "|");
					FPrint(fh, pname);
					FPrint(fh, "|");
					FPrint(fh, px.ToString());
					FPrint(fh, "|");
					FPrint(fh, pz.ToString());
					FPrintln(fh, "");
				}
			}
		}
		CloseFile(fh);
		return true;
	}
}
