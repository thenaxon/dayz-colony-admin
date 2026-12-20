// DayZ Colony Admin in-game script.
// Appended to init.c by patch_init.py.

class ColonyPlayerState
{
	string uid;
	string steam64;
	string name;
	float x;
	float y;
	float z;
	float dir;
	float health;
	float blood;
	int alive;
	int unconscious;
	int vehicle;
}

class ColonyState
{
	int seq;
	string world;
	float worldSize;
	int hour;
	int minute;
	ref array<ref ColonyPlayerState> players;

	void ColonyState()
	{
		players = new array<ref ColonyPlayerState>;
	}
}

class ColonyCommand
{
	string id;
	string type;
	string uid;
	float x;
	float z;
	string item;
	int count;
	string mode;
	string text;
}

class ColonyResult
{
	string id;
	int ok;
	string code;
	string item;
	int count;
	int dropped;
}

class ColonyStructure
{
	string type;
	float x;
	float y;
	float z;
	int parts;
}

class ColonyStructures
{
	int seq;
	int complete;
	ref array<ref ColonyStructure> items;

	void ColonyStructures()
	{
		items = new array<ref ColonyStructure>;
	}
}

class ColonyMission extends CustomMission
{
	const string COLONY_DIR = "$profile:colony";
	const float STATE_INTERVAL = 2.0;
	const float COMMAND_INTERVAL = 0.5;
	const float START_MARKER_DELAY = 30.0;
	const string NOTIFY_ICON = "set:dayz_gui image:notification_friend";
	const float SCAN_CELL_SIZE = 480.0;
	const float SCAN_BOX_MARGIN = 20.0;
	const float SCAN_MIN_Y = -200.0;
	const float SCAN_MAX_Y = 1500.0;
	const float SCAN_CELL_INTERVAL = 0.25;
	const float SCAN_SLOW_INTERVAL = 1.0;
	const float SCAN_START_DELAY = 120.0;
	const float SCAN_PAUSE = 1800.0;
	const float SCAN_SLOW_MS = 15.0;
	const int SCAN_SLOW_CELL_LIMIT = 100;

	protected float m_StateTimer;
	protected float m_CommandTimer;
	protected float m_StartTimer;
	protected int m_Seq;
	protected bool m_StartedWritten;
	protected float m_ScanClock;
	protected float m_ScanNextStart;
	protected float m_ScanStepTimer;
	protected float m_ScanDelay;
	protected bool m_ScanActive;
	protected bool m_ScanDisabled;
	protected bool m_ScanStartLogged;
	protected int m_ScanCol;
	protected int m_ScanRow;
	protected int m_ScanCols;
	protected int m_ScanRows;
	protected float m_ScanWorldSize;
	protected int m_ScanCells;
	protected int m_ScanSlowCells;
	protected int m_ScanEntityCount;
	protected float m_ScanStartClock;
	protected float m_ScanMaxMs;
	protected float m_ScanTotalMs;
	protected int m_StructureSeq;
	protected ref array<ref ColonyStructure> m_ScanItems;

	override void OnInit()
	{
		super.OnInit();

		// Create the directories through MakeDirectory.
		MakeDirectory(COLONY_DIR);
		MakeDirectory(COLONY_DIR + "/cmd");
		MakeDirectory(COLONY_DIR + "/res");
		ClearCommands();

		m_StateTimer = 0;
		m_CommandTimer = 0;
		m_StartTimer = 0;
		m_Seq = 0;
		m_StartedWritten = false;
		m_ScanClock = 0;
		m_ScanNextStart = SCAN_START_DELAY;
		m_ScanStepTimer = 0;
		m_ScanDelay = SCAN_CELL_INTERVAL;
		m_ScanActive = false;
		m_ScanDisabled = false;
		m_ScanStartLogged = false;
		m_ScanCol = 0;
		m_ScanRow = 0;
		m_ScanCols = 0;
		m_ScanRows = 0;
		m_ScanWorldSize = 0;
		m_ScanCells = 0;
		m_ScanSlowCells = 0;
		m_ScanEntityCount = 0;
		m_ScanStartClock = 0;
		m_ScanMaxMs = 0;
		m_ScanTotalMs = 0;
		m_StructureSeq = 0;
		m_ScanItems = new array<ref ColonyStructure>;
		WriteState();
	}

	override void OnUpdate(float timeslice)
	{
		super.OnUpdate(timeslice);

		if (!m_StartedWritten)
		{
			m_StartTimer += timeslice;
			if (m_StartTimer >= START_MARKER_DELAY)
			{
				m_StartedWritten = true;
				WriteStartedMarker();
			}
		}

		m_StateTimer += timeslice;
		if (m_StateTimer >= STATE_INTERVAL)
		{
			m_StateTimer = 0;
			WriteState();
		}

		m_CommandTimer += timeslice;
		if (m_CommandTimer >= COMMAND_INTERVAL)
		{
			m_CommandTimer = 0;
			PollCommand();
		}

		UpdateStructureScan(timeslice);
	}

	void WriteStartedMarker()
	{
		FileHandle handle = OpenFile(COLONY_DIR + "/started.txt", FileMode.WRITE);
		if (handle != 0)
		{
			FPrint(handle, "started");
			CloseFile(handle);
		}
	}

	void ClearCommands()
	{
		TStringArray names = new TStringArray;
		string fileName;
		FileAttr fileAttr;
		// Remove stale command files with FindFile, FindNextFile, CloseFindFile and DeleteFile.
		FindFileHandle handle = FindFile(COLONY_DIR + "/cmd/*.json", fileName, fileAttr, FindFileFlags.DIRECTORIES);
		if (handle)
		{
			if (fileName != "")
				names.Insert(fileName);
			while (FindNextFile(handle, fileName, fileAttr))
			{
				if (fileName != "")
					names.Insert(fileName);
			}
			CloseFindFile(handle);
		}

		for (int i = 0; i < names.Count(); i++)
		{
			DeleteFile(COLONY_DIR + "/cmd/" + names.Get(i));
		}
	}

	void WriteState()
	{
		m_Seq++;

		ColonyState state = new ColonyState();
		state.seq = m_Seq;

		// Read the world name, world size and in-game time.
		string worldName;
		g_Game.GetWorldName(worldName);
		worldName.ToLower();
		state.world = worldName;

		float worldSize = 0;
		if (g_Game.GetWorld())
			worldSize = g_Game.GetWorld().GetWorldSize();
		state.worldSize = worldSize;

		float dayTime = g_Game.GetDayTime();
		int hour = Math.Floor(dayTime);
		int minute = Math.Floor((dayTime - hour) * 60);
		if (hour < 0)
			hour = 0;
		if (hour > 23)
			hour = 23;
		if (minute < 0)
			minute = 0;
		if (minute > 59)
			minute = 59;
		state.hour = hour;
		state.minute = minute;

		array<Man> players = new array<Man>;
		g_Game.GetPlayers(players);
		for (int i = 0; i < players.Count(); i++)
		{
			PlayerBase player = PlayerBase.Cast(players.Get(i));
			if (!player)
				continue;

			PlayerIdentity identity = player.GetIdentity();
			if (!identity)
				continue;

			ColonyPlayerState ps = new ColonyPlayerState();
			ps.uid = identity.GetId();
			ps.steam64 = identity.GetPlainId();
			ps.name = identity.GetName();

			// Read position and orientation.
			vector pos = player.GetPosition();
			vector ori = player.GetOrientation();
			ps.x = pos[0];
			ps.y = pos[1];
			ps.z = pos[2];

			float dir = ori[0];
			if (dir < 0)
				dir += 360;
			if (dir >= 360)
				dir -= 360;
			ps.dir = dir;

			// Read health and blood.
			ps.health = player.GetHealth("GlobalHealth", "Health");
			ps.blood = player.GetHealth("GlobalHealth", "Blood");

			// Read player state flags.
			ps.alive = 0;
			if (player.IsAlive())
				ps.alive = 1;
			ps.unconscious = 0;
			if (player.IsUnconscious())
				ps.unconscious = 1;
			ps.vehicle = 0;
			if (player.IsInVehicle())
				ps.vehicle = 1;

			state.players.Insert(ps);
		}

		// Save with JsonFileLoader.SaveFile only, not JsonSaveFile.
		string errorMessage;
		if (!JsonFileLoader<ColonyState>.SaveFile(COLONY_DIR + "/state.json", state, errorMessage))
		{
			Print("[colony] failed to write state.json: " + errorMessage);
		}
	}

	void PollCommand()
	{
		string fileName;
		FileAttr fileAttr;
		// Look for the next command file.
		FindFileHandle handle = FindFile(COLONY_DIR + "/cmd/*.json", fileName, fileAttr, FindFileFlags.DIRECTORIES);
		if (!handle)
			return;

		string foundName = fileName;
		CloseFindFile(handle);

		if (foundName == "")
			return;

		ProcessCommandFile(COLONY_DIR + "/cmd/" + foundName, foundName);
	}

	string InferCommandId(string fileName)
	{
		if (fileName.Length() <= 5)
			return "";
		return fileName.Substring(0, fileName.Length() - 5);
	}

	bool IsValidCommandId(string cmdId)
	{
		if (cmdId.Length() != 20)
			return false;
		string digits = "0123456789";
		string hex = "0123456789abcdef";
		for (int i = 0; i < 13; i++)
		{
			if (digits.IndexOf(cmdId.Get(i)) == -1)
				return false;
		}
		if (cmdId.Get(13) != "-")
			return false;
		for (int j = 14; j < 20; j++)
		{
			if (hex.IndexOf(cmdId.Get(j)) == -1)
				return false;
		}
		return true;
	}

	void ProcessCommandFile(string path, string fileName)
	{
		ColonyCommand cmd;
		string errorMessage;
		// Load with JsonFileLoader.LoadFile only, not JsonLoadFile.
		bool loaded = JsonFileLoader<ColonyCommand>.LoadFile(path, cmd, errorMessage);

		// Delete the command file before executing it.
		DeleteFile(path);

		if (!loaded || !cmd)
		{
			string fallbackId = InferCommandId(fileName);
			if (IsValidCommandId(fallbackId))
				WriteResult(fallbackId, 0, "unreadable_command", "", 0, 0);
			return;
		}

		if (cmd.id == "")
			cmd.id = InferCommandId(fileName);

		if (!IsValidCommandId(cmd.id))
			return;

		string code = "";
		string item = "";
		int count = 0;
		int dropped = 0;
		bool ok = false;
		if (cmd.type == "teleport")
		{
			ok = HandleTeleport(cmd, code);
		}
		else if (cmd.type == "spawn")
		{
			ok = HandleSpawn(cmd, code, item, count, dropped);
		}
		else if (cmd.type == "heal")
		{
			ok = HandleHeal(cmd, code);
		}
		else if (cmd.type == "notify")
		{
			ok = HandleNotify(cmd, code);
		}
		else
		{
			code = "unknown_command";
		}

		int okValue = 0;
		if (ok)
			okValue = 1;
		WriteResult(cmd.id, okValue, code, item, count, dropped);
	}

	void WriteResult(string cmdId, int ok, string code, string item, int count, int dropped)
	{
		if (!IsValidCommandId(cmdId))
			return;

		ColonyResult result = new ColonyResult();
		result.id = cmdId;
		result.ok = ok;
		result.code = code;
		result.item = item;
		result.count = count;
		result.dropped = dropped;

		string errorMessage;
		if (!JsonFileLoader<ColonyResult>.SaveFile(COLONY_DIR + "/res/" + cmdId + ".json", result, errorMessage))
		{
			Print("[colony] failed to write result file: " + errorMessage);
		}
	}

	PlayerBase FindPlayerByUid(string uid)
	{
		if (uid == "")
			return null;

		array<Man> players = new array<Man>;
		g_Game.GetPlayers(players);
		for (int i = 0; i < players.Count(); i++)
		{
			PlayerBase player = PlayerBase.Cast(players.Get(i));
			if (!player)
				continue;
			PlayerIdentity identity = player.GetIdentity();
			if (!identity)
				continue;
			if (identity.GetId() == uid)
				return player;
		}
		return null;
	}

	// Teleport the player root like DeveloperTeleport.SetPlayerPosition on the server.
	void TeleportPlayerRoot(PlayerBase player, vector position)
	{
		Object playerRoot = player;

		// Use the vehicle transport when the player is in a vehicle.
		HumanCommandVehicle hcv = player.GetCommand_Vehicle();
		if (hcv)
			playerRoot = hcv.GetTransport();

		// Resolve the root object of an unconscious player.
		HumanCommandUnconscious hcu = player.GetCommand_Unconscious();
		if (hcu)
		{
			Class.CastTo(playerRoot, player.GetParent());
			if (playerRoot != player.GetTransportCache())
				playerRoot = null;
		}

		if (playerRoot == null)
			playerRoot = player;

		// Keep the target above sea level and move the player on the server.
		if (position[1] < g_Game.SurfaceGetSeaLevel())
			position[1] = g_Game.SurfaceGetSeaLevel();

		if (g_Game.IsServer())
			playerRoot.SetPosition(position);
	}

	bool HandleTeleport(ColonyCommand cmd, out string code)
	{
		if (cmd.uid == "")
		{
			code = "uid_missing";
			return false;
		}

		PlayerBase player = FindPlayerByUid(cmd.uid);
		if (!player)
		{
			code = "player_not_found";
			return false;
		}

		// Validate the player state before moving.
		if (!player.IsAlive())
		{
			code = "player_dead";
			return false;
		}
		if (player.IsUnconscious())
		{
			code = "player_unconscious";
			return false;
		}
		if (player.IsInVehicle())
		{
			code = "player_in_vehicle";
			return false;
		}
		// Check world bounds and the target surface.
		float worldSize = g_Game.GetWorld().GetWorldSize();
		if (cmd.x < 0 || cmd.z < 0 || cmd.x > worldSize || cmd.z > worldSize)
		{
			code = "outside_map";
			return false;
		}

		float targetY = g_Game.SurfaceY(cmd.x, cmd.z);
		if (targetY < g_Game.SurfaceGetSeaLevel() || g_Game.SurfaceIsSea(cmd.x, cmd.z))
		{
			code = "target_in_sea";
			return false;
		}

		vector target = Vector(cmd.x, targetY, cmd.z);
		TeleportPlayerRoot(player, target);
		code = "teleported";
		return true;
	}

	bool IsValidClassName(string className)
	{
		if (className == "" || className.Length() > 80)
			return false;
		string allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_";
		for (int i = 0; i < className.Length(); i++)
		{
			if (allowed.IndexOf(className.Get(i)) == -1)
				return false;
		}
		return true;
	}

	// Only existing, spawnable and non-human/non-building classes are allowed.
	bool IsAllowedSpawnClass(string className)
	{
		string cfgPath = "";
		if (g_Game.ConfigIsExisting("CfgVehicles " + className))
		{
			cfgPath = "CfgVehicles " + className;
		}
		else if (g_Game.ConfigIsExisting("CfgWeapons " + className))
		{
			cfgPath = "CfgWeapons " + className;
		}
		else if (g_Game.ConfigIsExisting("CfgMagazines " + className))
		{
			cfgPath = "CfgMagazines " + className;
		}

		if (cfgPath == "")
			return false;

		if (g_Game.ConfigGetInt(cfgPath + " scope") != 2)
			return false;
		if (g_Game.IsKindOf(className, "Man"))
			return false;
		if (g_Game.IsKindOf(className, "DZ_LightAI"))
			return false;
		if (g_Game.IsKindOf(className, "House"))
			return false;

		return true;
	}

	// Fill magazines and item quantity after spawning.
	void InitSpawnedEntity(EntityAI entity)
	{
		if (!entity)
			return;

		if (entity.IsMagazine())
		{
			Magazine mag = Magazine.Cast(entity);
			if (mag)
				mag.ServerSetAmmoMax();
			return;
		}

		if (entity.IsInherited(ItemBase))
		{
			ItemBase item = ItemBase.Cast(entity);
			if (item && item.HasQuantity())
				item.SetQuantityMax();
		}
	}

	// Spawn an object on the surface.
	bool SpawnOnGroundAt(string className, vector pos)
	{
		Object obj = g_Game.CreateObjectEx(className, pos, ECE_PLACE_ON_SURFACE);
		if (!obj)
			return false;
		EntityAI entity = EntityAI.Cast(obj);
		InitSpawnedEntity(entity);
		return true;
	}

	vector RandomNearPosition(PlayerBase player)
	{
		// Random offset around the player.
		float angle = Math.RandomFloat(0, Math.PI * 2);
		float distance = Math.RandomFloat(1.0, 2.0);
		vector playerPos = player.GetPosition();
		float px = playerPos[0] + Math.Cos(angle) * distance;
		float pz = playerPos[2] + Math.Sin(angle) * distance;
		float py = playerPos[1] + 0.5;
		return Vector(px, py, pz);
	}

	bool HandleSpawn(ColonyCommand cmd, out string code, out string item, out int count, out int dropped)
	{
		item = cmd.item;
		count = 0;
		dropped = 0;
		if (!IsValidClassName(cmd.item))
		{
			code = "invalid_item";
			return false;
		}
		if (!IsAllowedSpawnClass(cmd.item))
		{
			code = "item_not_allowed";
			return false;
		}
		if (cmd.count < 1 || cmd.count > 20)
		{
			code = "invalid_count";
			return false;
		}

		if (cmd.mode == "ground")
			return SpawnGroundMode(cmd, code, count, dropped);
		if (cmd.mode == "near")
			return SpawnNearMode(cmd, code, count, dropped);
		if (cmd.mode == "inventory")
			return SpawnInventoryMode(cmd, code, count, dropped);

		code = "unknown_mode";
		return false;
	}

	bool SpawnGroundMode(ColonyCommand cmd, out string code, out int count, out int dropped)
	{
		dropped = 0;
		float worldSize = g_Game.GetWorld().GetWorldSize();
		if (cmd.x < 0 || cmd.z < 0 || cmd.x > worldSize || cmd.z > worldSize)
		{
			code = "outside_map";
			return false;
		}

		vector pos = Vector(cmd.x, g_Game.SurfaceY(cmd.x, cmd.z), cmd.z);
		int spawned = 0;
		for (int i = 0; i < cmd.count; i++)
		{
			if (SpawnOnGroundAt(cmd.item, pos))
				spawned++;
		}

		if (spawned < 1)
		{
			code = "spawn_failed";
			return false;
		}
		count = spawned;
		code = "spawned_ground";
		return true;
	}

	bool SpawnNearMode(ColonyCommand cmd, out string code, out int count, out int dropped)
	{
		dropped = 0;
		PlayerBase player = FindPlayerByUid(cmd.uid);
		if (!player)
		{
			code = "player_not_found";
			return false;
		}

		int spawned = 0;
		for (int i = 0; i < cmd.count; i++)
		{
			vector pos = RandomNearPosition(player);
			if (SpawnOnGroundAt(cmd.item, pos))
				spawned++;
		}

		if (spawned < 1)
		{
			code = "spawn_failed";
			return false;
		}
		count = spawned;
		code = "spawned_near";
		return true;
	}

	bool SpawnInventoryMode(ColonyCommand cmd, out string code, out int count, out int dropped)
	{
		PlayerBase player = FindPlayerByUid(cmd.uid);
		if (!player)
		{
			code = "player_not_found";
			return false;
		}

		int spawned = 0;
		int droppedCount = 0;
		for (int i = 0; i < cmd.count; i++)
		{
			EntityAI entity = null;
			// Try the inventory first.
			if (player.GetInventory())
				entity = player.GetInventory().CreateInInventory(cmd.item);

			if (entity)
			{
				InitSpawnedEntity(entity);
				spawned++;
			}
			else
			{
				vector playerPos = player.GetPosition();
				float px = playerPos[0] + Math.RandomFloat(-0.5, 0.5);
				float pz = playerPos[2] + Math.RandomFloat(-0.5, 0.5);
				vector groundPos = Vector(px, playerPos[1] + 0.5, pz);
				if (SpawnOnGroundAt(cmd.item, groundPos))
				{
					spawned++;
					droppedCount++;
				}
			}
		}

		if (spawned < 1)
		{
			code = "spawn_failed";
			return false;
		}
		count = spawned;
		dropped = droppedCount;
		if (droppedCount > 0)
		{
			code = "spawned_inventory_partly";
		}
		else
		{
			code = "spawned_inventory";
		}
		return true;
	}

	bool HandleHeal(ColonyCommand cmd, out string code)
	{
		if (cmd.uid == "")
		{
			code = "uid_missing";
			return false;
		}

		PlayerBase player = FindPlayerByUid(cmd.uid);
		if (!player)
		{
			code = "player_not_found";
			return false;
		}
		if (!player.IsAlive())
		{
			code = "player_dead";
			return false;
		}

		// Reset damage zones and vitals.
		DamageSystem.ResetAllZones(player);
		player.SetHealthMax("GlobalHealth", "Health");
		player.SetHealthMax("GlobalHealth", "Blood");

		// Stop all bleeding sources.
		BleedingSourcesManagerServer bleedingManager = player.GetBleedingManagerServer();
		if (bleedingManager)
			bleedingManager.RemoveAllSources();
		player.SetBleedingBits(0);

		// Reset modifiers.
		ModifiersManager modifiers = player.GetModifiersManager();
		if (modifiers)
			modifiers.ResetAll();

		// Remove all agents; hunger stays unchanged.
		player.RemoveAllAgents();

		// Refill water and energy to their maximum.
		if (player.GetPlayerStats())
		{
			PlayerStat<float> waterStat = player.GetStatWater();
			if (waterStat)
				waterStat.Set(waterStat.GetMax());
			PlayerStat<float> energyStat = player.GetStatEnergy();
			if (energyStat)
				energyStat.Set(energyStat.GetMax());
		}

		// Wake an unconscious player.
		if (player.IsUnconscious())
			DayZPlayerSyncJunctures.SendPlayerUnconsciousness(player, false);

		code = "healed";
		return true;
	}

	bool HandleNotify(ColonyCommand cmd, out string code)
	{
		if (cmd.text == "")
		{
			code = "text_missing";
			return false;
		}
		if (cmd.text.Length() > 500)
		{
			code = "text_too_long";
			return false;
		}

		// Send a notification to one player or to all players.
		if (cmd.uid == "")
		{
			array<Man> players = new array<Man>;
			g_Game.GetPlayers(players);
			for (int i = 0; i < players.Count(); i++)
			{
				PlayerBase player = PlayerBase.Cast(players.Get(i));
				if (player)
					NotificationSystem.SendNotificationToPlayerExtended(player, 10, "Admin", cmd.text, NOTIFY_ICON);
			}
			code = "notified_all";
			return true;
		}

		PlayerBase target = FindPlayerByUid(cmd.uid);
		if (!target)
		{
			code = "player_not_found";
			return false;
		}
		NotificationSystem.SendNotificationToPlayerExtended(target, 10, "Admin", cmd.text, NOTIFY_ICON);
		code = "notified";
		return true;
	}

	// Structure scan setup.
	void BeginStructureScan()
	{
		float worldSize = 0;
		if (g_Game.GetWorld())
			worldSize = g_Game.GetWorld().GetWorldSize();
		if (worldSize <= 0)
		{
			m_ScanNextStart = m_ScanClock + SCAN_PAUSE;
			return;
		}

		m_ScanWorldSize = worldSize;
		int count = Math.Ceil(worldSize / SCAN_CELL_SIZE);
		if (count < 1)
			count = 1;
		m_ScanCols = count;
		m_ScanRows = count;
		m_ScanCol = 0;
		m_ScanRow = 0;
		m_ScanCells = 0;
		m_ScanSlowCells = 0;
		m_ScanEntityCount = 0;
		m_ScanMaxMs = 0;
		m_ScanTotalMs = 0;
		m_ScanDelay = SCAN_CELL_INTERVAL;
		m_ScanStepTimer = 0;
		m_ScanStartClock = m_ScanClock;
		m_ScanItems = new array<ref ColonyStructure>;
		m_ScanActive = true;
		if (!m_ScanStartLogged)
		{
			m_ScanStartLogged = true;
			Print("[colony] structure scan started");
		}
	}

	// Structure and map building class checks.
	bool IsStructureClass(EntityAI entity)
	{
		if (entity.IsInherited(BaseBuildingBase))
			return true;
		if (entity.IsInherited(TentBase))
			return true;
		if (entity.IsInherited(UndergroundStash))
			return true;
		if (entity.IsInherited(HescoBox))
			return true;
		if (entity.IsInherited(SeaChest))
			return true;
		if (entity.IsInherited(WoodenCrate))
			return true;
		if (entity.IsInherited(Barrel_ColorBase))
			return true;
		return false;
	}

	// Count built construction parts.
	int CountBuiltParts(BaseBuildingBase building)
	{
		int count = 0;
		Construction construction = building.GetConstruction();
		if (!construction)
			return 0;

		map<string, ref ConstructionPart> constructionParts = construction.GetConstructionParts();
		if (!constructionParts)
			return 0;

		for (int i = 0; i < constructionParts.Count(); i++)
		{
			ConstructionPart part = constructionParts.GetElement(i);
			if (part && part.IsBuilt())
				count++;
		}
		return count;
	}

	void AddScanStructure(EntityAI entity, vector pos)
	{
		ColonyStructure item = new ColonyStructure();
		// Store type, position and part count.
		item.type = entity.GetType();
		item.x = pos[0];
		item.y = pos[1];
		item.z = pos[2];
		item.parts = 0;
		if (entity.IsInherited(BaseBuildingBase))
		{
			BaseBuildingBase building = BaseBuildingBase.Cast(entity);
			if (building)
				item.parts = CountBuiltParts(building);
		}
		m_ScanItems.Insert(item);
	}

	void AdvanceScanCell()
	{
		m_ScanCol++;
		if (m_ScanCol >= m_ScanCols)
		{
			m_ScanCol = 0;
			m_ScanRow++;
		}
	}

	// Query dynamic entities in a box.
	void ScanNextCell()
	{
		if (!m_ScanActive)
			return;
		if (m_ScanRow >= m_ScanRows)
		{
			FinishStructureScan();
			return;
		}

		int col = m_ScanCol;
		int row = m_ScanRow;
		float minX = col * SCAN_CELL_SIZE;
		float minZ = row * SCAN_CELL_SIZE;
		float maxX = minX + SCAN_CELL_SIZE;
		float maxZ = minZ + SCAN_CELL_SIZE;
		if (maxX > m_ScanWorldSize)
			maxX = m_ScanWorldSize;
		if (maxZ > m_ScanWorldSize)
			maxZ = m_ScanWorldSize;

		AdvanceScanCell();

		vector boxMin = Vector(minX - SCAN_BOX_MARGIN, SCAN_MIN_Y, minZ - SCAN_BOX_MARGIN);
		vector boxMax = Vector(maxX + SCAN_BOX_MARGIN, SCAN_MAX_Y, maxZ + SCAN_BOX_MARGIN);

		float startedAt = g_Game.GetTickTime();
		array<EntityAI> entities = new array<EntityAI>;
		DayZPlayerUtils.SceneGetEntitiesInBox(boxMin, boxMax, entities, QueryFlags.DYNAMIC);
		for (int i = 0; i < entities.Count(); i++)
		{
			EntityAI entity = entities.Get(i);
			if (!entity)
				continue;
			m_ScanEntityCount++;
			if (!IsStructureClass(entity))
				continue;
			if (entity.GetHierarchyParent() != null)
				continue;

			vector pos = entity.GetPosition();
			// Each object belongs to the cell of its origin so it is not counted twice.
			if (pos[0] < minX || pos[0] > maxX)
				continue;
			if (pos[0] == maxX && col < m_ScanCols - 1)
				continue;
			if (pos[2] < minZ || pos[2] > maxZ)
				continue;
			if (pos[2] == maxZ && row < m_ScanRows - 1)
				continue;

			AddScanStructure(entity, pos);
		}

		float durationMs = (g_Game.GetTickTime() - startedAt) * 1000.0;
		if (durationMs < 0)
			durationMs = 0;
		m_ScanCells++;
		m_ScanTotalMs += durationMs;
		if (durationMs > m_ScanMaxMs)
			m_ScanMaxMs = durationMs;
		if (durationMs > SCAN_SLOW_MS)
		{
			m_ScanSlowCells++;
			m_ScanDelay = SCAN_SLOW_INTERVAL;
			if (m_ScanSlowCells > SCAN_SLOW_CELL_LIMIT)
			{
				AbortStructureScan();
				return;
			}
		}
	}

	// Log scan abort.
	void AbortStructureScan()
	{
		m_ScanActive = false;
		m_ScanDisabled = true;
		m_ScanItems = new array<ref ColonyStructure>;
		Print(string.Format("[colony] structure scan aborted: %1 cells over 15 ms.", m_ScanSlowCells));
	}

	// Log scan summary.
	void FinishStructureScan()
	{
		m_ScanActive = false;
		m_ScanNextStart = m_ScanClock + SCAN_PAUSE;

		int objectCount = 0;
		if (m_ScanItems)
			objectCount = m_ScanItems.Count();
		float avgMs = 0;
		if (m_ScanCells > 0)
			avgMs = m_ScanTotalMs / m_ScanCells;
		float passSeconds = m_ScanClock - m_ScanStartClock;

		WriteStructures();
		Print(string.Format("[colony] structure scan: cells=%1 objects=%2 slow=%3 entities=%4 maxMs=%5 avgMs=%6 totalMs=%7 durationSec=%8", m_ScanCells, objectCount, m_ScanSlowCells, m_ScanEntityCount, m_ScanMaxMs, avgMs, m_ScanTotalMs, passSeconds));
	}

	void WriteStructures()
	{
		m_StructureSeq++;
		ColonyStructures result = new ColonyStructures();
		result.seq = m_StructureSeq;
		result.complete = 1;
		if (m_ScanItems)
			result.items = m_ScanItems;

		string errorMessage;
		if (!JsonFileLoader<ColonyStructures>.SaveFile(COLONY_DIR + "/structures.json", result, errorMessage))
		{
			Print("[colony] failed to write structures.json: " + errorMessage);
		}
		m_ScanItems = new array<ref ColonyStructure>;
	}

	void UpdateStructureScan(float timeslice)
	{
		m_ScanClock += timeslice;
		if (m_ScanDisabled)
			return;
		if (!m_ScanActive)
		{
			if (m_ScanClock < m_ScanNextStart)
				return;
			BeginStructureScan();
			return;
		}

		m_ScanStepTimer += timeslice;
		if (m_ScanStepTimer < m_ScanDelay)
			return;
		m_ScanStepTimer = 0;
		m_ScanDelay = SCAN_CELL_INTERVAL;
		ScanNextCell();
	}
}
