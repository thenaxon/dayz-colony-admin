class CustomMission extends MissionServer
{
    void CustomMission()
    {
    }

    override void OnInit()
    {
        super.OnInit();
    }

    override void OnUpdate(float timeslice)
    {
        super.OnUpdate(timeslice);
    }
}

void main()
{
    HiveLoad();
    Mission mission = CreateCustomMission();
    g_Game.SetMission(mission);
}

Mission CreateCustomMission(string path)
{
    return new CustomMission();
}